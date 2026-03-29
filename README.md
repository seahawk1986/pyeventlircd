# pyeventlirc

This is an experimental program to try out different key repeat filters

## Installation

Install uv: https://docs.astral.sh/uv/ - on Systems with snap you can use the following command:
```shell
sudo snap install astral-uv --classic
```

Install Python 3.14 (if your system doesn't have it):
```shell
uv python install 3.14
```

In the project directory run 
```shell
uv sync
```
to install the required dependencies.

## Configuration

Linux Input Devices require two udev attributes to be handled by pyeventlirc:
```udev
ACTION=="add", SUBSYSTEM=="input", \
  ENV{ID_VENDOR_ID}=="05a4", ENV{ID_MODEL_ID}=="9881", \
  ENV{pyeventlircd_enable}="true", \
  ENV{pyeventlircd_evmap}="hama-mce.evmap"
```

The evmaps need to be placed in /etc/pyeventlirc/maps/ and have the following syntax:
```
name: "hama-mce"

keys:
  SHIFT_CTRL_KEY_T:
    target: KEY_YELLOW
    filters: []
  CTRL_KEY_M: 
    target: KEY_BLUE
  CTRL_KEY_I:
    target:  KEY_GREEN
  CTRL_KEY_E:
    target:  KEY_RED
  CTRL_KEY_O:
    target:  KEY_VIDEO
  CTRL_KEY_G:
    target:  KEY_MEDIA
  CTRL_KEY_R:
    target:  KEY_RECORD
  SHIFT_CTRL_KEY_F:
    target:  KEY_FORWARD
  SHIFT_CTRL_KEY_B:
    target:  KEY_REWIND
  CTRL_KEY_T:
    target:  KEY_TV
  SHIFT_CTRL_KEY_M:
    target:  KEY_AUDIO
  KEY_UP:
    filters:
      - { type: "count_offset", value: 2 }
  KEY_DOWN:
    filters:
      - { type: "pattern", value: 2 }
  KEY_LEFT:
    filters:
      - { type: "none" }
  KEY_RIGHT:
    filters:
      - { type: "time_gap", value: 0.3 }
  default:
    filters: [{ type: "ignore_all" }]
```

The name can be an arbitrary string.

For each key you can optionally set a `target` name if you want to change the name that is used on the lirc socket of the program.

To control the repeat behavior, you can use one or more filters - 

 * `none` allows all repeats to pass (default)
 * `ignore_all` ignores all repeats
 * `count_offset` ignores the first repeats given by the value variable
 * `time_gap` forces minimum distances between repeated keypresses, e.g. value: 0.3 means 300 ms
 * `pattern` calculates the modulo of the number of repeats and only let's a repeat pass if the result is 0 - so if a remote sends each repeat 3 times, set it to 3

## Usage
```shell
$ uv run main.py -h
usage: pyeventlircd [-h] [-s LIRC_SOCKET] [-l {CRITICAL,FATAL,ERROR,WARN,WARNING,INFO,DEBUG,NOTSET}]

read events from input devices and output them on a lircd-compatible socket

options:
  -h, --help            show this help message and exit
  -s, --lirc-socket LIRC_SOCKET
                        path of the lirc-compatible socket to create
  -l, --loglevel {CRITICAL,FATAL,ERROR,WARN,WARNING,INFO,DEBUG,NOTSET}
                        set loglevel (default: WARNING)
```

## Starting pyeventlircd
```shell
sudo uv run main.py
```

