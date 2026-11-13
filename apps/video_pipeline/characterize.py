import argparse, os
from dotenv import load_dotenv
from pipeline import run_files, scan_root

load_dotenv()

def main():
    p = argparse.ArgumentParser(prog="characterize")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_vid = sub.add_parser("video")
    p_vid.add_argument("paths", nargs="+")
    p_vid.add_argument("--move-to", default=None)

    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--root", default=os.getenv("MB_INBOX", "/mnt/nas/media/raw_media"))
    p_scan.add_argument("--move-to", default=os.getenv("MB_MOVE_TO"))
    p_scan.add_argument(
        "--allow-legacy-scan",
        action="store_true",
        help="Explicitly allow legacy scan mode (disabled by default).",
    )

    args = p.parse_args()
    if args.cmd == "video":
        run_files(args.paths, move_to=args.move_to)
    else:
        legacy_scan_enabled = os.getenv("MB_ENABLE_LEGACY_SCAN", "0") == "1"
        if not (args.allow_legacy_scan or legacy_scan_enabled):
            raise SystemExit(
                "Legacy scan workflow is retired. Use processing jobs instead "
                "(or pass --allow-legacy-scan for a manual one-off run)."
            )
        scan_root(args.root, move_to=args.move_to)

if __name__ == "__main__":
    main()
