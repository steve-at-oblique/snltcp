"""Run SNLTCP with snltcp_config.json: python3 snltcp_serial."""
import argparse
import json
from pathlib import Path
import sys

from .dispatcher import Dispatcher, serve
from .config import load_config, serial_settings, validate
from .wire import read_serial_chunk
from . import __version__


def banner():
    print(f'SNLTCP daemon {__version__}  BSD 2-clause\nCopyright 2026 Steve Jennen',
          file=sys.stderr, flush=True)


def log(message):
    print(message, file=sys.stderr, flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=f'SNLTCP daemon {__version__}')
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--port', help='serial device, e.g. /dev/ttyACM0')
    transport.add_argument('--stdio', action='store_true', help='binary framed stdin/stdout harness')
    parser.add_argument('--config', help='JSON settings; defaults to snltcp_config.json if present')
    parser.add_argument('--check-config', action='store_true', help='validate and print settings without opening serial')
    parser.add_argument('--drive', action='append', default=[], metavar='N=PATH')
    parser.add_argument('--baud', type=int)
    parser.add_argument('--stop-bits', type=float, choices=(1, 1.5, 2))
    parser.add_argument('--rtscts', action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument('--trace', action=argparse.BooleanOptionalAction, default=None,
                        help='log frame exchanges and rejected frames')
    parser.add_argument('--channel_stats', '--channel-stats', dest='channel_stats',
                        action=argparse.BooleanOptionalAction, default=None,
                        help='log channel opens/closes, active/peak counts and shutdown summary')
    args = parser.parse_args(argv)
    try:
        config_path = args.config
        if config_path is None and not args.stdio and Path('snltcp_config.json').exists():
            config_path = 'snltcp_config.json'
        config = load_config(config_path) if config_path else {}
        overrides = {}
        for value in args.drive:
            number, sep, path = value.partition('=')
            if not sep or number not in tuple('12345678') or not path.strip():
                parser.error('--drive requires N=existing-directory, with N from 1 to 8')
            if number in overrides:
                parser.error('duplicate --drive number')
            overrides[number] = path
        config['drives'] = dict(config.get('drives', {}), **overrides)
        for option, field in [('port', 'serial_port'), ('baud', 'baud_rate'),
                              ('stop_bits', 'stop_bits'), ('rtscts', 'rtscts'),
                              ('trace', 'trace'), ('channel_stats', 'channel_stats')]:
            value = getattr(args, option)
            if value is not None:
                config[field] = value
        config = validate(config, require_serial=not args.stdio)
        if args.check_config:
            print(json.dumps(config, indent=2))
            return 0
        drives = config['drives']
        if args.stdio:
            banner()
            class StandardPort:
                read = staticmethod(sys.stdin.buffer.read)

                @staticmethod
                def write(data):
                    count = sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                    return count
            serve(StandardPort(), Dispatcher(drives, channel_stats=log if config['channel_stats'] else None),
                  trace=log if config['trace'] else None)
        else:
            try:
                import serial
            except ImportError:
                parser.error('serial mode requires: python3 -m pip install -r host/requirements.txt')
            with serial.Serial(**serial_settings(config)) as port:
                banner()
                serve(port, Dispatcher(drives, channel_stats=log if config['channel_stats'] else None,
                                       require_reset=True),
                      trace=log if config['trace'] else None, read_chunk=read_serial_chunk,
                      serial_idle=True)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f'SNLTCP: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
