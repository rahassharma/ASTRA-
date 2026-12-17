"""Create a build context from locally installed trusted Arduino toolchains.

Never copy live device headers, other project files, credentials or environment
variables. Review and pin the base image, core and library versions separately.
"""
import argparse
import shutil
from pathlib import Path
from worker import ROOT, SKETCH


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True, type=Path)
    parser.add_argument('--arduino-cli', required=True, type=Path)
    parser.add_argument('--arduino-data', required=True, type=Path)
    parser.add_argument('--arduino-libraries', required=True, type=Path)
    args = parser.parse_args()
    context=args.context.resolve()
    if context.exists() and any(context.iterdir()):
        parser.error('Context directory must be empty.')
    context.mkdir(parents=True,exist_ok=True)
    if not args.arduino_cli.is_file() or not args.arduino_data.is_dir() or not args.arduino_libraries.is_dir():
        parser.error('CLI, data directory and library directory must exist.')
    shutil.copy2(args.arduino_cli,context/'arduino-cli')
    # No build cache, credentials or unrelated installed platforms.
    dest=context/'arduino-data';dest.mkdir()
    for file in args.arduino_data.iterdir():
        if file.is_file() and (file.name.endswith('.json') or file.name.endswith('.sig')):
            shutil.copy2(file,dest/file.name)
    for vendor in ('arduino','builtin'):
        source=args.arduino_data/'packages'/vendor
        if source.is_dir():
            shutil.copytree(source,dest/'packages'/vendor,symlinks=False)
    libraries=context/'arduino-user'/'libraries'
    libraries.mkdir(parents=True)
    required=('ArduinoJson','DHT_sensor_library','OneWire','DallasTemperature','ArduinoBLE','BH1750','Crypto')
    optional=('Adafruit_Unified_Sensor','Arduino_ESP32_OTA','ArduinoHttpClient','Arduino_DebugUtils')
    for name in required+optional:
        source=args.arduino_libraries/name
        if not source.is_dir():
            if name in required: parser.error('Missing required library: '+name)
            continue
        # Do not accidentally follow a library symlink into unrelated files.
        if source.is_symlink() or any(p.is_symlink() for p in source.rglob('*')):
            parser.error('Library contains a symbolic link: '+name)
        shutil.copytree(source,libraries/name,symlinks=False)
    for path in (SKETCH,SKETCH.parent/'wifi_ble.h',SKETCH.parent/'wifi_store.h',ROOT/'tools/uno-build-worker/worker.py',ROOT/'tools/uno-build-worker/container_entry.py'):
        output=context/path.relative_to(ROOT);output.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,output)
    shutil.copy2(Path(__file__).with_name('Dockerfile'),context/'Dockerfile')
    print('Created toolchain-only context. It contains no generated device headers.')

if __name__=='__main__': main()
