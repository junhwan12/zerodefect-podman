"""Compatibility entry point for the existing DEV copy writer and manual CLI."""
from retention_policy import copy_root, main, store_copy, sweep

if __name__ == "__main__":
    main()
