# Build using the minimal trusted toolchain context created by make_context.py.
# Resolve and review the base image digest and dependencies before deployment.
FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'cryptography==46.0.5'
COPY arduino-cli /usr/local/bin/arduino-cli
COPY arduino-data /opt/arduino-data
COPY arduino-user /opt/arduino-user
COPY 03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino /opt/astra/03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino
COPY 03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/wifi_ble.h 03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/wifi_store.h /opt/astra/03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/
COPY tools/uno-build-worker/worker.py tools/uno-build-worker/container_entry.py /opt/astra/tools/uno-build-worker/
# Arduino CLI initializes this small inventory on first use. Keep the toolchain
# immutable while redirecting that file to the per-container tmpfs.
RUN ln -s /tmp/arduino-inventory.yaml /opt/arduino-data/inventory.yaml \
    && chmod -R a+rX /opt/arduino-data /opt/arduino-user /opt/astra && chmod a+rx /usr/local/bin/arduino-cli
ENV HOME=/tmp ARDUINO_DIRECTORIES_DATA=/opt/arduino-data ARDUINO_DIRECTORIES_USER=/opt/arduino-user ARDUINO_DIRECTORIES_DOWNLOADS=/tmp/arduino-downloads
USER 65532:65532
WORKDIR /opt/astra/tools/uno-build-worker
ENTRYPOINT ["python", "-B", "container_entry.py"]
