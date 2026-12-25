import sys
import os

os.umask(0o077)
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--capture":
        import asyncio
        from .recorder import serve

        asyncio.run(serve(int(sys.argv[2]), int(sys.argv[3]), "--guest" in sys.argv[4:]))
    else:
        from .service import main

        main()
