"""Command line interface

See `east` for the command syntax.
"""

import argparse
import logging
import sys
import warnings

_logger = logging.getLogger(__file__)

def main(argv:list[str]|None=None) -> int:
    """Command line entry point

    Arguments
    ---------

      - `argv`: command line arguments (default `sys.argv[1:]`)

    Returns
    -------

      - `int`: exit code (0 on success)
    """
    parser = argparse.ArgumentParser(prog="east",
        epilog="See https://www.eudoxys.com/east for full documentation.")
    parser.add_argument("command",choices=["build"],help="build the model, print its summary, and write its files")
    parser.add_argument("-t","--time",help="UTC hour of 2018, e.g., '2018-07-02 20:00' (default is the peak hour)")
    parser.add_argument("-o","--output",default="east_2018",help="output folder (default %(default)s)")
    parser.add_argument("--version",action="version",version=f"%(prog)s {sys.modules[__package__].__version__}")
    parser.add_argument("-d","--debug",action="store_true",help="enable debug logging and traceback on exceptions")
    parser.add_argument("-w","--warning",action="store_true",help="enable warning messages from python")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING)
    if not args.warning:
        warnings.simplefilter("ignore")

    try:
        from east.model import Model # pylint: disable=import-outside-toplevel
        model = Model(args.time)
        print(model.summary().to_string())
        model.write(args.output)
        return 0
    except Exception as err: # pylint: disable=broad-exception-caught
        if args.debug:
            raise
        print(f"ERROR [east]: {err}",file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
