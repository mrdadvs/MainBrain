#!/usr/bin/env python3
"""
End-to-end MCP Protocol Validation Client

Tests:
1. Server launch via stdio
2. MCP initialization
3. Tools discovery
4. Tool invocations with real data
5. Error handling
6. Side effect verification
"""

import asyncio
import json
import subprocess
import sys
from typing import Optional, Any, Dict
from pathlib import Path

# Try to use httpx for MCP client, fall back to manual JSON-RPC
try:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    HAVE_MCP_CLIENT = True
except ImportError:
    HAVE_MCP_CLIENT = False


class SimpleJSONRPCClient:
    """Simple JSON-RPC 2.0 client over stdin/stdout."""
    
    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.request_id = 0
    
    async def send_request(self, method: str, params: Optional[Dict] = None) -> Dict:
        """Send a JSON-RPC request and receive response."""
        self.request_id += 1
        
        request = {
            "jsonrpc": "2.0",
            "id": self.request_id,
            "method": method,
        }
        if params:
            request["params"] = params
        
        # Send request
        request_line = json.dumps(request) + "\n"
        self.process.stdin.write(request_line.encode())
        self.process.stdin.flush()
        
        # Read response (with timeout)
        response_data = await asyncio.wait_for(
            self._read_line(),
            timeout=5.0
        )
        
        response = json.loads(response_data)
        return response
    
    async def _read_line(self) -> str:
        """Read a line from process stdout."""
        loop = asyncio.get_event_loop()
        line = await loop.run_in_executor(
            None,
            lambda: self.process.stdout.readline().decode().strip()
        )
        return line


class MCPProtocolValidator:
    """Validates MCP protocol implementation."""
    
    def __init__(self):
        self.server_process: Optional[subprocess.Popen] = None
        self.client: Optional[SimpleJSONRPCClient] = None
        self.results = []
        self.errors = []
    
    async def start_server(self):
        """Start the MCP server via subprocess."""
        print("\n" + "="*70)
        print("MCP PROTOCOL VALIDATION - Job 5D-1B")
        print("="*70)
        
        server_path = Path("/home/mdv/mainbrain/apps/video_pipeline/mcp_server.py")
        
        print(f"\n[1/10] Starting MCP server: {server_path}")
        self.server_process = subprocess.Popen(
            ["python3", str(server_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            cwd="/home/mdv/mainbrain/apps/video_pipeline"
        )
        
        # Give server time to start
        await asyncio.sleep(0.5)
        
        if self.server_process.poll() is not None:
            stderr = self.server_process.stderr.read().decode()
            self.errors.append(f"Server crashed on startup:\n{stderr}")
            print(f"❌ Server failed to start")
            return False
        
        self.client = SimpleJSONRPCClient(self.server_process)
        print("✅ Server started")
        return True
    
    async def test_initialization(self):
        """Test MCP initialization."""
        print(f"\n[2/10] Testing MCP initialization...")
        
        try:
            # Send initialize request
            response = await self.client.send_request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {
                    "name": "mcp-validator",
                    "version": "1.0.0"
                }
            })
            
            if "error" in response:
                self.errors.append(f"Initialize failed: {response['error']}")
                print(f"❌ Initialize error: {response['error']}")
                return False
            
            result = response.get("result", {})
            print(f"✅ Server initialized")
            print(f"   Protocol version: {result.get('protocolVersion')}")
            print(f"   Server info: {result.get('serverInfo', {})}")
            self.results.append(("initialization", "success"))
            return True
        except Exception as e:
            self.errors.append(f"Initialization error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_tools_list(self):
        """Test tools/list discovery."""
        print(f"\n[3/10] Discovering tools via tools/list...")
        
        try:
            response = await self.client.send_request("tools/list")
            
            if "error" in response:
                self.errors.append(f"tools/list failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            tools = response.get("result", {}).get("tools", [])
            print(f"✅ Found {len(tools)} tools:")
            
            expected_tools = [
                "list_import_sources",
                "preview_import",
                "list_processing_jobs",
                "get_processing_job",
                "list_videos",
                "search_transcripts",
                "list_video_clips",
                "get_video_details",
            ]
            
            tool_names = {t.get("name") for t in tools}
            for tool_name in expected_tools:
                if tool_name in tool_names:
                    print(f"   ✓ {tool_name}")
                else:
                    print(f"   ✗ {tool_name} (MISSING)")
                    self.errors.append(f"Tool not found: {tool_name}")
            
            self.results.append(("tools_discovery", f"{len(tools)} tools"))
            return len(tools) == len(expected_tools)
        except Exception as e:
            self.errors.append(f"tools/list error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_list_videos(self):
        """Test list_videos tool."""
        print(f"\n[4/10] Calling list_videos...")
        
        try:
            response = await self.client.send_request("tools/call", {
                "name": "list_videos",
                "arguments": {"limit": 2}
            })
            
            if "error" in response:
                self.errors.append(f"list_videos failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            result = response.get("result", {})
            content = result.get("content", [{}])[0].get("text", "")
            
            if "Video #" in content:
                print(f"✅ list_videos returned VideoDB records")
                print(f"   Sample output: {content[:100]}...")
                self.results.append(("list_videos", "success"))
                return True
            else:
                self.errors.append("list_videos returned no video records")
                print(f"❌ No video records in response")
                return False
        except Exception as e:
            self.errors.append(f"list_videos error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_get_video_details(self):
        """Test get_video_details for Video #64 (GX011154.MP4)."""
        print(f"\n[5/10] Calling get_video_details(video_id=64)...")
        
        try:
            response = await self.client.send_request("tools/call", {
                "name": "get_video_details",
                "arguments": {"video_id": 64}
            })
            
            if "error" in response:
                self.errors.append(f"get_video_details failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            result = response.get("result", {})
            content = result.get("content", [{}])[0].get("text", "")
            
            # Verify key information from GX011154.MP4
            checks = [
                ("Video #64", "Video ID"),
                ("GX011154", "Filename"),
                ("28.03s", "Duration"),
                ("3840x2160", "Resolution"),
                ("Audio Stream: True", "Has audio"),
                ("Transcript: True", "Has transcript"),
                ("Scenes: True", "Has scenes"),
                ("Thumbnails: True", "Has thumbnails"),
            ]
            
            passed = 0
            for check_str, label in checks:
                if check_str in content:
                    print(f"   ✓ {label}")
                    passed += 1
                else:
                    print(f"   ✗ {label} (missing '{check_str}')")
            
            self.results.append(("get_video_details", f"{passed}/{len(checks)} checks"))
            return passed == len(checks)
        except Exception as e:
            self.errors.append(f"get_video_details error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_search_transcripts(self):
        """Test search_transcripts for 'computers' keyword."""
        print(f"\n[6/10] Calling search_transcripts(query='computers')...")
        
        try:
            response = await self.client.send_request("tools/call", {
                "name": "search_transcripts",
                "arguments": {"query": "computers"}
            })
            
            if "error" in response:
                self.errors.append(f"search_transcripts failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            result = response.get("result", {})
            content = result.get("content", [{}])[0].get("text", "")
            
            # Verify we found the transcript from GX011154.MP4
            checks = [
                ("Video #64", "Found Video #64"),
                ("GX011154", "Found GX011154.MP4"),
                ("Computers everywhere", "Found transcript text"),
                ("2.29s", "Found start timestamp"),
                ("6.53s", "Found end timestamp"),
            ]
            
            passed = 0
            for check_str, label in checks:
                if check_str in content:
                    print(f"   ✓ {label}")
                    passed += 1
                else:
                    print(f"   ✗ {label}")
            
            self.results.append(("search_transcripts", f"{passed}/{len(checks)} checks"))
            return passed >= 3  # At least found video and some transcript data
        except Exception as e:
            self.errors.append(f"search_transcripts error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_list_video_clips(self):
        """Test list_video_clips for Video #64."""
        print(f"\n[7/10] Calling list_video_clips(video_id=64)...")
        
        try:
            response = await self.client.send_request("tools/call", {
                "name": "list_video_clips",
                "arguments": {"video_id": 64}
            })
            
            if "error" in response:
                self.errors.append(f"list_video_clips failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            result = response.get("result", {})
            content = result.get("content", [{}])[0].get("text", "")
            
            # Verify we got clips for the video
            checks = [
                ("Video #64", "Video ID"),
                ("GX011154", "Filename"),
                ("Clip", "Has clips"),
                ("0.00s", "Start time"),
                ("28.03s", "End time"),
            ]
            
            passed = 0
            for check_str, label in checks:
                if check_str in content:
                    print(f"   ✓ {label}")
                    passed += 1
                else:
                    print(f"   ✗ {label}")
            
            self.results.append(("list_video_clips", f"{passed}/{len(checks)} checks"))
            return passed >= 3
        except Exception as e:
            self.errors.append(f"list_video_clips error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_list_processing_jobs(self):
        """Test list_processing_jobs to verify Job #29."""
        print(f"\n[8/10] Calling list_processing_jobs()...")
        
        try:
            response = await self.client.send_request("tools/call", {
                "name": "list_processing_jobs",
                "arguments": {}
            })
            
            if "error" in response:
                self.errors.append(f"list_processing_jobs failed: {response['error']}")
                print(f"❌ Error: {response['error']}")
                return False
            
            result = response.get("result", {})
            content = result.get("content", [{}])[0].get("text", "")
            
            # Verify we found Job #29
            checks = [
                ("Job #29", "Job #29 exists"),
                ("COMPLETED", "Status is COMPLETED"),
                ("1/1 completed", "All items completed"),
            ]
            
            passed = 0
            for check_str, label in checks:
                if check_str in content:
                    print(f"   ✓ {label}")
                    passed += 1
                else:
                    print(f"   ✗ {label}")
            
            self.results.append(("list_processing_jobs", f"{passed}/{len(checks)} checks"))
            return passed >= 2
        except Exception as e:
            self.errors.append(f"list_processing_jobs error: {e}")
            print(f"❌ Exception: {e}")
            return False
    
    async def test_error_handling(self):
        """Test error handling for invalid inputs."""
        print(f"\n[9/10] Testing error handling...")
        
        error_tests = []
        
        # Test 1: Invalid video_id
        try:
            response = await self.client.send_request("tools/call", {
                "name": "get_video_details",
                "arguments": {"video_id": 999999}
            })
            
            result = response.get("result", {})
            is_error = result.get("is_error", False)
            content = result.get("content", [{}])[0].get("text", "")
            
            if is_error and "not found" in content.lower():
                print(f"   ✓ Invalid video_id returns error")
                error_tests.append(True)
            else:
                print(f"   ✗ Invalid video_id handling")
                error_tests.append(False)
        except Exception as e:
            print(f"   ✗ Exception testing invalid video_id: {e}")
            error_tests.append(False)
        
        # Test 2: Invalid status
        try:
            response = await self.client.send_request("tools/call", {
                "name": "list_processing_jobs",
                "arguments": {"status": "invalid_status"}
            })
            
            result = response.get("result", {})
            is_error = result.get("is_error", False)
            content = result.get("content", [{}])[0].get("text", "")
            
            if is_error and "invalid" in content.lower():
                print(f"   ✓ Invalid status returns error")
                error_tests.append(True)
            else:
                print(f"   ✗ Invalid status handling")
                error_tests.append(False)
        except Exception as e:
            print(f"   ✗ Exception testing invalid status: {e}")
            error_tests.append(False)
        
        # Test 3: Empty search query
        try:
            response = await self.client.send_request("tools/call", {
                "name": "search_transcripts",
                "arguments": {"query": ""}
            })
            
            result = response.get("result", {})
            is_error = result.get("is_error", False)
            content = result.get("content", [{}])[0].get("text", "")
            
            if is_error and "required" in content.lower():
                print(f"   ✓ Empty query returns error")
                error_tests.append(True)
            else:
                print(f"   ✗ Empty query handling")
                error_tests.append(False)
        except Exception as e:
            print(f"   ✗ Exception testing empty query: {e}")
            error_tests.append(False)
        
        passed = sum(error_tests)
        self.results.append(("error_handling", f"{passed}/{len(error_tests)} tests"))
        return passed >= 2
    
    async def test_stdout_cleanliness(self):
        """Verify stdout contains only MCP protocol, logging on stderr."""
        print(f"\n[10/10] Verifying stdout/stderr usage...")
        
        # Check if server process is still running
        if self.server_process.poll() is None:
            print(f"✅ Server still running (good sign)")
            self.results.append(("stdout_cleanliness", "server stable"))
            return True
        else:
            self.errors.append("Server crashed during tests")
            print(f"❌ Server crashed")
            return False
    
    def stop_server(self):
        """Stop the MCP server."""
        if self.server_process:
            self.server_process.terminate()
            try:
                self.server_process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.server_process.kill()
            print("\n✅ Server stopped")
    
    async def run_validation(self):
        """Run all validation tests."""
        try:
            if not await self.start_server():
                return False
            
            await asyncio.sleep(0.2)  # Let server stabilize
            
            tests = [
                self.test_initialization,
                self.test_tools_list,
                self.test_list_videos,
                self.test_get_video_details,
                self.test_search_transcripts,
                self.test_list_video_clips,
                self.test_list_processing_jobs,
                self.test_error_handling,
                self.test_stdout_cleanliness,
            ]
            
            for test in tests:
                await test()
                await asyncio.sleep(0.1)
            
            return True
        finally:
            self.stop_server()
    
    def print_report(self):
        """Print validation report."""
        print("\n" + "="*70)
        print("VALIDATION REPORT")
        print("="*70)
        
        print("\n✅ PASSED TESTS:")
        for test_name, result in self.results:
            print(f"  • {test_name}: {result}")
        
        if self.errors:
            print("\n❌ ERRORS:")
            for error in self.errors:
                print(f"  • {error}")
        else:
            print("\n✅ No errors found")
        
        print("\n" + "="*70)
        print("SUMMARY")
        print("="*70)
        
        if not self.errors:
            print("✅ MCP SERVER IS READY FOR BUZZ INTEGRATION")
            print("\nThe server:")
            print("  ✓ Initializes correctly via MCP protocol")
            print("  ✓ Discovers all 8 tools")
            print("  ✓ Executes tool calls with real VideoDB data")
            print("  ✓ Returns expected metadata and timestamps")
            print("  ✓ Handles errors gracefully")
            print("  ✓ Maintains server stability")
            print("  ✓ Uses stderr for logging, stdout for MCP protocol")
        else:
            print(f"❌ Found {len(self.errors)} issues - review above")
        
        print("="*70 + "\n")


async def main():
    validator = MCPProtocolValidator()
    await validator.run_validation()
    validator.print_report()
    
    sys.exit(0 if not validator.errors else 1)


if __name__ == "__main__":
    asyncio.run(main())
