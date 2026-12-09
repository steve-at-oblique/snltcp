# SNLTCP

SNLTCP 1.1.5 combines host file access and TCP networking over one serial
link. The resident driver supports QIMSI Gold USB with SMSQ/E (`SER2IDR`)
and stock QDOS on a 128K QL (`SER2H`). The host daemon needs Python 3.10 or
newer and pyserial.

## Features

- One resident driver and one host daemon provide `SNL1_`–`SNL8_` and `TCP_`.
- Map up to eight host directories. List directories and create subdirectories,
  copy, overwrite, rename, delete, seek, or truncate files, and preserve QDOS
  file headers, dates, and versions.
- Connect to TCP services with QLTerm or QLBrowser. For HTTPS browsing,
  QLBrowser can use the bundled host helper.
- Recover after a daemon restart by closing stale channels and reopening them.
  The driver establishes a fresh session without a QL reboot or driver reload.
- Keep up to four TCP sockets open alongside SNL file channels. Each socket
  has its own 128-byte read buffer.
- Interleave SNL and TCP operations on the same serial link. The driver
  retains back-to-back frames and matches replies by service, operation,
  and sequence.
- Transfer SNL file data in raw blocks. TCP and link control use CRC-16.
- On QIMSI, a large SNL file copy ran while QLTerm exchanged text in both
  directions and QLBrowser loaded HTTPS pages.

## Install the QL driver

1. Transfer the [SNLTCP 1.1.5 binary](bin/snltcp) and the [SuperBASIC loader](tools/install_bas)
   to a drive the QL can already use, such as `WIN1_`.
2. Boot SMSQ/E with earlier SNL and TCP drivers disabled. At the SuperBASIC
   prompt, load and run the loader, adjusting the drive name as needed.

   ```basic
   LOAD WIN1_install_bas
   RUN
   ```

3. When prompted for the driver filename, enter `WIN1_snltcp` or the name you
   used when transferring the binary. The loader reserves resident memory,
   loads the binary, and calls its entry point. Check for
   `SNLTCP Driver 1.1.5` and `Install result: 0`.

On stock QDOS, boot with earlier serial drivers disabled. Set the baud
rate and load the binary directly. This example assumes the binary is on
`MDV1_`.

```basic
BAUD 9600
p=RESPR(14638)
LBYTES MDV1_snltcp,p
CALL p
```

Set the daemon to the stock QL's serial adapter and use 9600 baud, 8 data
bits, no parity, two stop bits, and RTS/CTS with a cable that carries the
handshake signals.

You can install the driver before starting the daemon. The first SNL or TCP
operation establishes the session once the daemon is running.

## Install and configure the host daemon

Run these commands from the SNLTCP source directory on the computer attached
to the QL's serial link. The 1.1.5 resident needs the updated daemon for SNL.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r host/requirements.txt
cp snltcp_config.example.json snltcp_config.json
mkdir -p drive1
```

The [example configuration](snltcp_config.example.json) is a template.
Edit your local `snltcp_config.json` to match the host serial port and the
directories you want to expose. The example settings are:

```json
{
  "serial_port": "/dev/ttyACM0",
  "baud_rate": 9600,
  "stop_bits": 2,
  "rtscts": false,
  "trace": false,
  "channel_stats": false,
  "drives": {
    "1": "./drive1"
  }
}
```

| Setting | What to configure |
| --- | --- |
| `serial_port` | Serial device on the host. `/dev/ttyACM0` is a Linux example. |
| `baud_rate`, `stop_bits`, `rtscts` | Serial settings. The QIMSI USB example uses 9600, 8 data bits, no parity, 2 stop bits, and flow control off. |
| `drives` | Map at least one drive number, `"1"` through `"8"`, to an existing host directory. For example, `"1": "./drive1"` exposes that directory as `SNL1_`. Relative paths are resolved from the JSON file's directory. |
| `trace`, `channel_stats` | Optional booleans for serial frame diagnostics and file/socket open and close statistics. |

The local `snltcp_config.json` and top-level `drive1/` through `drive8/`
are ignored by Git.

Validate the configuration and start the daemon.

```sh
python3 snltcp_serial --check-config
python3 snltcp_serial
```

The daemon reads `snltcp_config.json` in the current directory by default.
Use `--config /path/to/settings.json` to choose another profile.
Command-line settings override JSON settings. For example, `--port` replaces
the configured serial port, and `--drive 2=/path/to/files` adds or replaces
drive 2. Relative `--drive` paths are resolved from the working directory.

Keep the daemon running while using SNLTCP and close any other program that
owns the host serial port. On the QL, run `DIR SNL1_` to check the mapping.
After restarting the daemon, close any stale QL channels and open them again.

## Use TCP applications

Applications can open `TCP_host:port` while SNL channels are active. TCP
connections originate on the daemon computer, so `127.0.0.1` refers to that
computer. QLTerm can connect to a TCP service using its address and port.

On the stock QL, QLTerm 3.00b3 may change the serial baud rate at startup.
The hardware test worked after selecting `SER1I` in QLTerm's Interface menu,
setting 9600 baud there, and then switching to Telnet.

For HTTPS in QLBrowser, start the bundled helper on the daemon computer in a
second terminal and leave both processes running.

```sh
python3 tools/https_helper.py
```

QLBrowser connects to the helper through `TCP_` at `127.0.0.1:8787`.
Plain HTTP uses the destination directly.

## Project documentation

- [Testing and development history](docs/TESTING_HISTORY.md)
- [Serial wire protocol](docs/WIRE.md)

## Related Projects

Interested in more software for the Sinclair QL? Visit my [GitHub profile](https://github.com/steve-at-oblique) for a collection of my other QL projects.

## Copyright

Copyright 2026 Steve Jennen. See [LICENSE](LICENSE) for the BSD 2-Clause
license and third-party notices.
