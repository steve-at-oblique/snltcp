"""JSON configuration using the existing SNL/TCP serial and drive keys."""
import json
from pathlib import Path

from .wire import RAW_IDLE_SECONDS

def load_config(path):
    path = Path(path).resolve()
    with path.open(encoding='utf-8') as source:
        config = json.load(source)
    if not isinstance(config, dict):
        raise ValueError('configuration must be a JSON object')
    drives = config.get('drives', {})
    if not isinstance(drives, dict):
        raise ValueError('drives must be an object mapping drive numbers to paths')
    resolved = {}
    for number, value in drives.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'drive {number}: path must be a nonempty string')
        location = Path(value).expanduser()
        if not location.is_absolute():
            location = path.parent / location
        resolved[number] = str(location.resolve())
    return dict(config, drives=resolved)


def validate(config, require_serial=True):
    port = config.get('serial_port')
    if (port is not None or require_serial) and (not isinstance(port, str) or not port.strip()):
        raise ValueError('serial_port must be a nonempty string (or use --port)')
    baud = config.get('baud_rate', 9600)
    if type(baud) is not int or baud <= 0:
        raise ValueError('baud_rate must be a positive integer')
    stop_bits = config.get('stop_bits', 2)
    if type(stop_bits) not in (int, float) or stop_bits not in (1, 1.5, 2):
        raise ValueError('stop_bits must be 1, 1.5 or 2')
    rtscts = config.get('rtscts', False)
    if type(rtscts) is not bool:
        raise ValueError('rtscts must be true or false')
    diagnostics = {}
    for name in ('trace', 'channel_stats'):
        value = config.get(name, False)
        if type(value) is not bool:
            raise ValueError(f'{name} must be true or false')
        diagnostics[name] = value
    drives = config.get('drives', {})
    if not isinstance(drives, dict) or not drives:
        raise ValueError('configure at least one SNL drive using drives or --drive N=PATH')
    normalized = {}
    for number, value in drives.items():
        if number not in tuple('12345678'):
            raise ValueError('drive numbers must be strings from 1 to 8')
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'drive {number}: path must be a nonempty string')
        location = Path(value).expanduser().resolve()
        if not location.is_dir():
            raise ValueError(f'drive {number}: directory does not exist: {location}')
        normalized[number] = str(location)
    return dict(serial_port=port, baud_rate=baud, stop_bits=stop_bits,
                rtscts=rtscts, drives=normalized, **diagnostics)


def serial_settings(config):
    return dict(port=config['serial_port'], baudrate=config['baud_rate'],
                stopbits=config['stop_bits'], rtscts=config['rtscts'],
                bytesize=8, parity='N', xonxoff=False, dsrdtr=False,
                timeout=RAW_IDLE_SECONDS, write_timeout=10)
