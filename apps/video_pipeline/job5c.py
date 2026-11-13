#!/usr/bin/env python3
"""
Job 5C CLI: Single-worker video characterization service.

Commands:
  run-once    - Process one pending job and exit
  run-worker  - Poll for pending jobs continuously
  status      - Display worker and job status
"""

import sys
import os
import argparse
import logging

sys.path.insert(0, os.path.dirname(__file__))

from worker import run_once, run_worker, status_command, setup_logging, TEMP_WORK_DIR


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='Job 5C: Single-worker video characterization service',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 job5c.py run-once                    # Process one job completely
  python3 job5c.py run-once --max-items 1    # Process one item only
  python3 job5c.py run-worker
  python3 job5c.py status
  WORKER_ID=custom-worker python3 job5c.py run-worker --log-level DEBUG
        """
    )
    
    # Global arguments
    parser.add_argument(
        '--log-level',
        default='INFO',
        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
        help='Logging level (default: INFO)'
    )
    
    # Subcommands
    subparsers = parser.add_subparsers(dest='command', help='Command to run')
    
    run_once_parser = subparsers.add_parser(
        'run-once',
        help='Process pending jobs (entire jobs by default) and exit'
    )
    run_once_parser.add_argument(
        '--max-items',
        type=int,
        default=None,
        help='Max items to process across all jobs (e.g., 1 processes one item then exits)'
    )
    
    subparsers.add_parser(
        'run-worker',
        help='Poll for pending jobs continuously (Ctrl+C to stop)'
    )
    
    subparsers.add_parser(
        'status',
        help='Display worker and job status'
    )
    
    # Parse arguments
    args = parser.parse_args()
    
    # Setup logging
    setup_logging(getattr(logging, args.log_level))
    logger = logging.getLogger(__name__)
    
    # Ensure work directory exists
    TEMP_WORK_DIR.mkdir(parents=True, exist_ok=True)
    
    logger.info(f"Job 5C Worker")
    logger.info(f"Work directory: {TEMP_WORK_DIR}")
    
    # Execute command
    if args.command == 'run-once':
        max_items = getattr(args, 'max_items', None)
        if max_items:
            logger.info(f"Running in one-shot mode, max {max_items} items")
        else:
            logger.info("Running in one-shot mode (complete jobs)")
        run_once(max_items=max_items)
    
    elif args.command == 'run-worker':
        logger.info("Running in continuous mode (Ctrl+C to stop)")
        run_worker()
    
    elif args.command == 'status':
        status_command()
    
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == '__main__':
    main()
