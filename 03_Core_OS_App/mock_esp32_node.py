import asyncio
import websockets
import json
import time
import math
import random

async def telemetry_loop(websocket):
    start_time = time.time()
    try:
        while True:
            current_ms = int((time.time() - start_time) * 1000)
            
            # Simulate realistic fluctuations around baseline values
            air_temp = 29.5 + random.gauss(0, 0.5)
            soil_temp = 26.0 + random.gauss(0, 0.2)
            humidity = 64.0 + random.gauss(0, 1.0)
            tds = 650.0 + random.gauss(0, 5.0)
            
            # Simulate sunlight with a sine wave day/night cycle proxy
            light_lux = 18500.0 + (math.sin(current_ms / 10000.0) * 8000.0)

            # Moisture dropping slightly over time or varying
            raw_moisture = 42.5 + random.gauss(0, 2.0) # More noisy
            ekf_moisture = 42.5 + random.gauss(0, 0.1) # Filtered

            payload = {
                "node_id": "ASTRA-ESP32-01",
                "timestamp_ms": current_ms,
                "raw_moisture": round(raw_moisture, 2),
                "ekf_moisture": round(ekf_moisture, 2),
                "soil_temp": round(soil_temp, 2),
                "air_temp": round(air_temp, 2),
                "humidity": round(humidity, 2),
                "tds": round(tds, 1),
                "light_lux": round(light_lux, 0),
                "ekf_noise_rejection": 98.2
            }

            json_str = json.dumps(payload)
            await websocket.send(json_str)
            print(f"Sent: {json_str}")
            
            await asyncio.sleep(2.0)
    except websockets.exceptions.ConnectionClosed:
        print("Client disconnected.")

async def main():
    print("Starting ASTRA Mock ESP32 Node on ws://localhost:81")
    async with websockets.serve(telemetry_loop, "0.0.0.0", 81):
        await asyncio.Future()  # run forever

if __name__ == "__main__":
    asyncio.run(main())
