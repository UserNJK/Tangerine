import multiprocessing

from citrusdesk.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # the Python container runs code in a child of this program
    raise SystemExit(main())
