"""Run the SNLTCP host daemon: python3 -m host --help."""
import argparse
from pathlib import Path
import sys

from .dispatcher import Dispatcher, serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    transport = parser.add_mutually_exclusive_group(required=True)
    transport.add_argument('--port', help='serial device, e.g. /dev/ttyACM0')
    transport.add_argument('--stdio', action='store_true', help='binary framed stdin/stdout harness')
    parser.add_argument('--drive', action='append', required=True, metavar='N=PATH')
    parser.add_argument('--baud', type=int, default=9600)
    parser.add_argument('--rtscts', action='store_true')
    args = parser.parse_args()
    drives = {}
    for value in args.drive:
        number, sep, path = value.partition('=')
        if not sep or number not in '12345678' or len(number) != 1 or not Path(path).is_dir():
            parser.error('--drive requires N=existing-directory, with N from 1 to 8')
        if number in drives:
            parser.error('duplicate drive number')
        drives[number] = path
    if args.baud <= 0:
        parser.error('--baud must be positive')
    try:
        if args.stdio:
            class StandardPort:
                read = staticmethod(sys.stdin.buffer.read)

                @staticmethod
                def write(data):
                    count = sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                    return count
            serve(StandardPort(), Dispatcher(drives))
        else:
            try:
                import serial
            except ImportError:
                parser.error('serial mode requires: python3 -m pip install -r host/requirements.txt')
            with serial.Serial(args.port, baudrate=args.baud, bytesize=8, parity='N',
                               stopbits=2, rtscts=args.rtscts, xonxoff=False,
                               dsrdtr=False, timeout=None, write_timeout=10) as port:
                serve(port, Dispatcher(drives))
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f'SNLTCP: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
