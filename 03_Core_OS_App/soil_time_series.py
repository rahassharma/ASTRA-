#!/usr/bin/env python3
"""
===================================================================================
ASTRA Soil Time-Series Data Collection & Aggregation Module
===================================================================================
Stores 30-minute interval soil readings for 1-7 days.
Computes rolling statistics for use in crop optimization.
Author: ASTRA v2.0 | NCSC 2026-27
===================================================================================
"""

import json
import os
import time
from typing import List, Dict, Optional, Tuple
import numpy as np
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta


@dataclass
class SoilReading:
    """Single soil sensor reading with timestamp."""
    timestamp_unix: int
    vwc_percent: float          # Volumetric Water Content
    soil_temp_c: float          # Soil temperature
    ec_ppm: float               # Electrical Conductivity / TDS
    air_temp_c: Optional[float] = None
    humidity_percent: Optional[float] = None
    light_lux: Optional[float] = None


class SoilTimeSeriesDB:
    """
    Persistent storage for soil readings over days.
    Uses JSON files (one per day) for portability.
    """

    def __init__(self, data_dir: str = "soil_data"):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)

    def _get_date_key(self, timestamp_unix: int) -> str:
        """Convert Unix timestamp to YYYY-MM-DD date key."""
        dt = datetime.fromtimestamp(timestamp_unix)
        return dt.strftime("%Y-%m-%d")

    def _get_file_path(self, date_key: str) -> str:
        """Get JSON file path for a date."""
        return os.path.join(self.data_dir, f"soil_{date_key}.json")

    def add_reading(self, reading: SoilReading) -> bool:
        """
        Store a single soil reading.

        Returns: True if successful, False otherwise
        """
        try:
            date_key = self._get_date_key(reading.timestamp_unix)
            file_path = self._get_file_path(date_key)

            # Load existing data for the day
            readings = []
            if os.path.exists(file_path):
                with open(file_path, 'r') as f:
                    data = json.load(f)
                    readings = data.get('readings', [])

            # Add new reading
            readings.append(asdict(reading))

            # Save back
            with open(file_path, 'w') as f:
                json.dump({
                    'date': date_key,
                    'readings': readings,
                    'last_updated': time.time()
                }, f, indent=2)

            return True
        except Exception as e:
            print(f"[SoilDB] Error adding reading: {e}")
            return False

    def get_readings_for_date(self, date_key: str) -> List[SoilReading]:
        """
        Retrieve all readings for a specific date (YYYY-MM-DD).

        Returns: List of SoilReading objects
        """
        file_path = self._get_file_path(date_key)
        if not os.path.exists(file_path):
            return []

        try:
            with open(file_path, 'r') as f:
                data = json.load(f)
                readings_dicts = data.get('readings', [])
                return [SoilReading(**r) for r in readings_dicts]
        except Exception as e:
            print(f"[SoilDB] Error reading {date_key}: {e}")
            return []

    def get_readings_for_window(self, days: int = 7) -> List[SoilReading]:
        """
        Retrieve all readings from the past N days (most recent back).

        Args: days (1-7, default 7)

        Returns: List of SoilReading objects, sorted by timestamp
        """
        readings = []
        now = datetime.now()

        for i in range(days):
            date = (now - timedelta(days=i)).date()
            date_key = date.strftime("%Y-%m-%d")
            readings.extend(self.get_readings_for_date(date_key))

        # Sort by timestamp (oldest first)
        readings.sort(key=lambda r: r.timestamp_unix)
        return readings

    def cleanup_old_data(self, retain_days: int = 30):
        """
        Delete JSON files older than retain_days.
        """
        try:
            cutoff_date = datetime.now() - timedelta(days=retain_days)
            for filename in os.listdir(self.data_dir):
                if not filename.startswith('soil_') or not filename.endswith('.json'):
                    continue

                date_str = filename[5:15]  # Extract YYYY-MM-DD
                try:
                    file_date = datetime.strptime(date_str, "%Y-%m-%d")
                    if file_date < cutoff_date:
                        os.remove(os.path.join(self.data_dir, filename))
                        print(f"[SoilDB] Cleaned up {filename}")
                except ValueError:
                    pass
        except Exception as e:
            print(f"[SoilDB] Error cleaning up: {e}")


class SoilAggregator:
    """Compute statistics from time-series readings."""

    @staticmethod
    def aggregate(readings: List[SoilReading]) -> Optional[Dict[str, any]]:
        """
        Compute aggregated statistics from readings.

        Returns: Dict with means, stds, min/max for VWC, temp, EC
        """
        if not readings:
            return None

        vwc_values = [r.vwc_percent for r in readings]
        temp_values = [r.soil_temp_c for r in readings]
        ec_values = [r.ec_ppm for r in readings]

        num_readings = len(readings)
        window_days = (readings[-1].timestamp_unix - readings[0].timestamp_unix) / 86400.0

        # Dry-down rate: linear regression slope of VWC over time
        if len(vwc_values) > 1:
            t = np.array([(r.timestamp_unix - readings[0].timestamp_unix) / 3600.0 for r in readings])
            vwc_array = np.array(vwc_values)
            try:
                slope = np.polyfit(t, vwc_array, 1)[0]
                dry_down_rate_per_day = slope * 24.0  # Convert hourly to daily
            except:
                dry_down_rate_per_day = 0.0
        else:
            dry_down_rate_per_day = 0.0

        # Temporal stability (inverse of coefficient of variation)
        vwc_cv = np.std(vwc_values) / np.mean(vwc_values) if np.mean(vwc_values) > 0 else 0
        stability = 1.0 / (1.0 + vwc_cv)  # Range [0, 1]

        return {
            'window_days': round(window_days, 2),
            'num_readings': num_readings,
            'vwc': {
                'mean': round(np.mean(vwc_values), 2),
                'std': round(np.std(vwc_values), 2),
                'min': round(np.min(vwc_values), 2),
                'max': round(np.max(vwc_values), 2),
            },
            'temp': {
                'mean': round(np.mean(temp_values), 2),
                'std': round(np.std(temp_values), 2),
                'min': round(np.min(temp_values), 2),
                'max': round(np.max(temp_values), 2),
            },
            'ec': {
                'mean': round(np.mean(ec_values), 2),
                'std': round(np.std(ec_values), 2),
                'min': round(np.min(ec_values), 2),
                'max': round(np.max(ec_values), 2),
            },
            'dry_down_rate_pct_per_day': round(dry_down_rate_per_day, 3),
            'temporal_stability': round(stability, 3),
            'first_reading_unix': readings[0].timestamp_unix,
            'last_reading_unix': readings[-1].timestamp_unix,
        }

    @staticmethod
    def quality_check(readings: List[SoilReading], window_days: int) -> Tuple[bool, str]:
        """
        Check if readings are sufficient for good statistics.

        Returns: (is_valid, message)
        """
        if not readings:
            return False, "No readings available"

        # Expect ~48 readings per day (30-minute intervals)
        expected_readings = int(window_days * 48)
        actual_readings = len(readings)

        if actual_readings < expected_readings * 0.7:
            return False, f"Insufficient data: {actual_readings} readings (expected ~{expected_readings})"

        # Check time span
        time_span_days = (readings[-1].timestamp_unix - readings[0].timestamp_unix) / 86400.0
        if time_span_days < window_days * 0.8:
            return False, f"Time window too short: {time_span_days:.1f} days (expected ~{window_days})"

        return True, "Data quality sufficient"


# Example usage
if __name__ == "__main__":
    db = SoilTimeSeriesDB("soil_data")

    # Simulate adding some readings
    base_time = int(time.time()) - (7 * 86400)  # 7 days ago
    for i in range(336):  # 7 days * 48 readings
        reading = SoilReading(
            timestamp_unix=base_time + (i * 1800),  # 30-minute intervals
            vwc_percent=42.5 + np.random.normal(0, 8),
            soil_temp_c=24.3 + np.random.normal(0, 4),
            ec_ppm=950 + np.random.normal(0, 120),
            air_temp_c=28.0 + np.random.normal(0, 3),
            humidity_percent=62.0 + np.random.normal(0, 10),
            light_lux=45000 + np.random.normal(0, 5000)
        )
        if i % 48 == 0:
            print(f"Added {i} readings...")
        db.add_reading(reading)

    print(f"\nTotal readings stored: {len(db.get_readings_for_window(7))}")

    # Aggregate
    readings = db.get_readings_for_window(7)
    agg = SoilAggregator.aggregate(readings)
    is_valid, msg = SoilAggregator.quality_check(readings, 7)

    print(f"\nAggregation Results:")
    print(f"  Valid: {is_valid} ({msg})")
    print(json.dumps(agg, indent=2))
