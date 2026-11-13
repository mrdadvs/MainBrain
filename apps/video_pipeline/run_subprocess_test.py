#!/usr/bin/env python3
"""Direct test with subprocess output to file."""

import subprocess
import sys
import os

os.chdir('/home/mdv/mainbrain/apps/video_pipeline')

# Run the actual test script with subprocess
result = subprocess.run(
    [sys.executable, 'write_test_results.py'],
    capture_output=True,
    text=True,
    timeout=10
)

# Write everything to file
with open('/tmp/job5b_final_results.txt', 'w') as f:
    f.write("=== STDOUT ===\n")
    f.write(result.stdout)
    f.write("\n=== STDERR ===\n")
    f.write(result.stderr)
    f.write(f"\n=== EXIT CODE ===\n{result.returncode}\n")

print("Results written to /tmp/job5b_final_results.txt")
