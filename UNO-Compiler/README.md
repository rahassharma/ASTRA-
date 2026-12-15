# ASTRA UNO R4 WiFi local compiler

This page compiles a ZIP of an Arduino sketch folder to the UNO R4 WiFi application `.bin` using Arduino CLI **on your computer**. It does not itself sign, upload, install, or create the UNO `.ota` package. Use the resulting `.bin` with ASTRA Admin → Updates → OTA Studio. Compiled firmware is device-specific and may contain Wi-Fi passwords, device credentials and CA data: keep the ZIP, computer, and binary private. Only compile source you trust; compilation is not sandboxed.

## One-time setup

1. Install Python 3.9+ and [Arduino CLI](https://arduino.github.io/arduino-cli/latest/installation/). Make sure `arduino-cli version` and `python --version` (Windows) or `python3 --version` (macOS/Linux) work in a terminal. Installing Arduino IDE does not necessarily install the separate `arduino-cli` command.
2. In that terminal, install the board package and libraries (internet needed for this step):

   ```sh
   arduino-cli core update-index
   arduino-cli core install arduino:renesas_uno
   arduino-cli lib install 'ArduinoJson@6.21.5' 'DHT sensor library' OneWire DallasTemperature ArduinoBLE BH1750 WebSockets
   ```

   In Windows Command Prompt, use double quotes instead of single quotes:

   ```bat
   arduino-cli lib install "ArduinoJson@6.21.5" "DHT sensor library" OneWire DallasTemperature ArduinoBLE BH1750 WebSockets
   ```

   Install any additional libraries used by **your** sketch. CLI may use a different configuration or library directory from Arduino IDE; see the Arduino CLI documentation if it cannot find a library. No libraries or toolchains are bundled in this download.

## Run and build

1. Open a terminal in this folder. Run `python astra_uno_compiler.py` on Windows, or `python3 astra_uno_compiler.py` on macOS/Linux. If the CLI is not on PATH, specify it with `--cli` followed by its full path. If port 8765 is in use, pass `--port 8766`.
2. Open the **local address printed by the helper** on the same computer. Do not open the HTML file directly: it needs the helper to run the compiler. Do not expose or proxy the helper to the internet.
3. ZIP the sketch folder, including its `.ino`, `arduino_secrets.h`, and any other required `.h` or source files. The main `.ino` must have the same name as its enclosing sketch folder (standard Arduino format). Alternatively use a ZIP with a single `.ino` at the root. An ASTRA starter ZIP containing `Setup.html` and one sketch folder also works; files outside the selected sketch folder are not compiled. Set the desired firmware version in the sketch/header before compiling. The page does not change the firmware version or device identity.
4. Select the ZIP and compile. The downloaded `ASTRA-UNO-R4.bin` is the **application binary**, not the bootloader or a signed OTA package. In Admin → Updates → OTA Studio, select the UNO R4 board and this `.bin`; package and sign it with the existing release key. Review the device and compiled version. Uploading and authorizing installation remain separate actions.

The helper binds only to `127.0.0.1`, uses an in-memory anti-CSRF token, and does not send the ZIP to an ASTRA service. It reuses core and installed-library build files while the helper is open; sketch sources are rebuilt to avoid stale object files. The first build may take minutes, and later builds are not guaranteed to be faster. Build files and extracted sources are stored in a temporary directory and normally removed when the helper exits (Ctrl+C); a crash or forced shutdown may leave them behind. The downloaded binary remains wherever your browser saves downloads. Arduino CLI's own configuration and caches follow Arduino's normal locations.

## Troubleshooting

- **arduino-cli not found:** install it and open a new terminal, or use `--cli`.
- **Platform/library not found:** complete the one-time setup above with the same CLI and account used to start the helper.
- **Missing `arduino_secrets.h`:** include your own private header in the ZIP next to the `.ino`; never commit or share it.
- **Wrong board or version:** this tool is fixed to `arduino:renesas_uno:unor4wifi`. It does not verify that the firmware's configured version or device ID matches the release metadata.
- **Slow build:** leave the helper running for cache reuse. Build times depend on your computer, Arduino toolchain, and changes; browser UI does not remove compilation work.
