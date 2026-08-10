#!/usr/bin/env python3
"""
===================================================================================
ASTRA Crop Optimization Engine v2.0
Real Multi-Factor Crop Selection Algorithm with Soil Time-Series Analysis
===================================================================================
Factors: soil aggregates (7-day history), market prices, weather, agronomy, ROI
Author: ASTRA v2.0 | NCSC 2026-27
===================================================================================
"""

import math
import json
import numpy as np
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any


@dataclass
class SoilAggregate:
    """Statistics computed over a time-window of soil sensor readings (e.g., 7 days)."""
    window_days: int
    num_readings: int

    # Volumetric Water Content (%)
    vwc_mean: float
    vwc_std: float
    vwc_min: float
    vwc_max: float

    # Temperature (°C)
    temp_mean: float
    temp_std: float
    temp_min: float
    temp_max: float

    # Electrical Conductivity / TDS (ppm)
    ec_mean: float
    ec_std: float
    ec_min: float
    ec_max: float

    # Derived metrics
    dry_down_rate_pct_per_day: float  # How fast soil dries (negative trend)
    temporal_stability: float  # 1.0 = perfectly stable, 0.0 = highly variable
    last_reading_timestamp: Optional[int] = None


@dataclass
class CropFitness:
    """Evaluation result for a single crop."""
    crop_key: str
    crop_name: str

    # Factor scores (0.0 - 1.0)
    soil_fitness: float           # pH, salinity, moisture range
    agronomic_fitness: float      # NPK balance, expected yield
    market_fitness: float         # Price trend, demand
    weather_fitness: float        # Forecast risk
    water_fitness: float          # Available water vs. requirement

    # Integrated metrics
    confidence: float             # Overall confidence (0.0 - 1.0)
    composite_score: float        # Weighted final rank
    predicted_yield_qtl_ha: float
    projected_price_rs_qtl: float
    expected_profit_rs_ha: float

    # Metadata
    rejection_reason: Optional[str] = None
    factors_explanation: Dict[str, str] = None  # Human-readable reasoning

    def __post_init__(self):
        if self.factors_explanation is None:
            self.factors_explanation = {}


class RealCropOptimizer:
    """
    Real Multi-Factor Crop Recommendation Engine.

    Uses weighted scoring across:
    1. Soil conditions (aggregated over time window)
    2. Agronomic suitability
    3. Market economics
    4. Weather risk
    5. Water availability
    """

    def __init__(self, crops_db: Dict[str, Dict[str, Any]]):
        self.crops_db = crops_db

        # Factor weights (sum to 1.0)
        self.weights = {
            'soil': 0.25,
            'agronomic': 0.20,
            'market': 0.20,
            'weather': 0.15,
            'water': 0.20
        }

    @staticmethod
    def compute_soil_fitness(
        crop: Dict[str, Any],
        soil_agg: SoilAggregate
    ) -> Tuple[float, Dict[str, str]]:
        """
        Evaluate soil suitability given aggregated sensor data.

        Returns: (fitness_score 0-1, explanation dict)
        """
        reasons = {}
        scores = []

        # 1. pH suitability
        ph_min, ph_max = crop.get('ph_range', [5.5, 7.5])
        soil_ph = 6.5  # TODO: add pH sensor
        ph_ok = ph_min <= soil_ph <= ph_max
        ph_score = 1.0 if ph_ok else max(0.1, 1.0 - (0.1 * abs(soil_ph - ph_min if soil_ph < ph_min else soil_ph - ph_max)))
        scores.append(ph_score)
        reasons['ph'] = f"Soil pH {soil_ph} {'within' if ph_ok else 'outside'} optimal range ({ph_min}-{ph_max})"

        # 2. Salinity (EC/TDS)
        salinity_limit = crop.get('salinity_limit', 2000)
        ec_ok = soil_agg.ec_mean <= salinity_limit
        ec_score = 1.0 if ec_ok else max(0.05, 1.0 - (soil_agg.ec_mean / (salinity_limit * 2.0)))
        scores.append(ec_score)
        reasons['salinity'] = f"EC {soil_agg.ec_mean:.0f} ppm {'within' if ec_ok else 'exceeds'} tolerance ({salinity_limit} ppm)"

        # 3. Moisture suitability (current window)
        optimal_vwc_range = crop.get('optimal_vwc', [30, 60])
        vwc_in_range = optimal_vwc_range[0] <= soil_agg.vwc_mean <= optimal_vwc_range[1]

        # Gaussian scoring: best at center of range
        range_center = (optimal_vwc_range[0] + optimal_vwc_range[1]) / 2.0
        range_width = optimal_vwc_range[1] - optimal_vwc_range[0]
        vwc_score = math.exp(-0.5 * ((soil_agg.vwc_mean - range_center) / (range_width / 3.0)) ** 2)
        scores.append(vwc_score)
        reasons['moisture'] = f"Mean VWC {soil_agg.vwc_mean:.1f}% {'ideal' if vwc_in_range else 'suboptimal'} for {range_center:.0f}%±{range_width/2:.0f}%"

        # 4. Temporal stability of moisture (low std dev = stable = good for rooting)
        vwc_stability_score = math.exp(-0.5 * (soil_agg.vwc_std / 15.0) ** 2)  # σ > 15% is unstable
        scores.append(vwc_stability_score)
        reasons['stability'] = f"Moisture stability score {vwc_stability_score:.2f} (std={soil_agg.vwc_std:.1f}%)"

        # 5. Temperature range suitability
        temp_min, temp_max = crop.get('temp_range', [10, 35])
        temp_ok = temp_min <= soil_agg.temp_mean <= temp_max
        temp_score = 1.0 if temp_ok else max(0.1, 1.0 - (0.1 * abs(soil_agg.temp_mean - temp_min if soil_agg.temp_mean < temp_min else soil_agg.temp_mean - temp_max)))
        scores.append(temp_score)
        reasons['temperature'] = f"Mean soil temp {soil_agg.temp_mean:.1f}°C {'within' if temp_ok else 'outside'} range ({temp_min}-{temp_max}°C)"

        fitness = np.mean(scores)
        return fitness, reasons

    @staticmethod
    def compute_agronomic_fitness(
        crop: Dict[str, Any],
        soil_npk: List[float],
        predicted_yield: float
    ) -> Tuple[float, Dict[str, str]]:
        """
        Evaluate agronomic suitability: NPK balance, expected yield.

        Returns: (fitness_score 0-1, explanation)
        """
        reasons = {}
        scores = []

        opt_n, opt_p, opt_k = crop.get('npk_opt', [100, 50, 50])
        cur_n, cur_p, cur_k = soil_npk

        # NPK gap penalty
        n_gap_pct = max(0, (opt_n - cur_n) / opt_n) if opt_n > 0 else 0
        p_gap_pct = max(0, (opt_p - cur_p) / opt_p) if opt_p > 0 else 0
        k_gap_pct = max(0, (opt_k - cur_k) / opt_k) if opt_k > 0 else 0

        avg_gap_pct = np.mean([n_gap_pct, p_gap_pct, k_gap_pct])
        npk_score = 1.0 - (avg_gap_pct * 0.8)  # Gap reduces score, but not catastrophically
        scores.append(max(0.2, npk_score))
        reasons['npk'] = f"N={cur_n:.0f}/{opt_n:.0f}, P={cur_p:.0f}/{opt_p:.0f}, K={cur_k:.0f}/{opt_k:.0f} (gap: {avg_gap_pct*100:.1f}%)"

        # Yield expectation
        baseline_yield = crop.get('yield', 30.0)
        yield_ratio = predicted_yield / baseline_yield if baseline_yield > 0 else 0.5
        yield_score = min(1.0, yield_ratio)  # Capped at baseline
        scores.append(yield_score)
        reasons['yield'] = f"Predicted {predicted_yield:.1f} qtl/ha (baseline {baseline_yield:.1f})"

        fitness = np.mean(scores)
        return fitness, reasons

    @staticmethod
    def compute_market_fitness(
        crop: Dict[str, Any],
        current_price: float,
        forecasted_price: float,
        price_trend: float  # positive = rising, negative = falling
    ) -> Tuple[float, Dict[str, str]]:
        """
        Evaluate market attractiveness: price level, trend, demand.

        Returns: (fitness_score 0-1, explanation)
        """
        reasons = {}
        scores = []

        baseline_msp = crop.get('mandi_price', 2500)

        # Price level score (higher is better, but avoid extreme prices)
        price_ratio = current_price / baseline_msp if baseline_msp > 0 else 1.0
        # Optimal is 1.2x baseline; very high (>1.5x) or low (<0.8x) are risky
        if 0.8 <= price_ratio <= 1.5:
            price_level_score = min(1.0, price_ratio)
        else:
            price_level_score = 0.6  # Outlier prices = lower confidence
        scores.append(price_level_score)
        reasons['price_level'] = f"Current ₹{current_price:.0f}/qtl vs baseline ₹{baseline_msp:.0f} (ratio {price_ratio:.2f})"

        # Price trend score
        trend_score = 0.5 + (price_trend / 100.0) * 0.5  # Trend normalized to [-100, +100]
        trend_score = max(0.2, min(1.0, trend_score))
        scores.append(trend_score)
        reasons['trend'] = f"Price trend: {price_trend:+.1f}% (forecast ₹{forecasted_price:.0f})"

        # Forecast vs current (if forecast > current, bullish)
        forecast_diff = (forecasted_price - current_price) / current_price if current_price > 0 else 0
        forecast_score = 0.5 + (forecast_diff * 0.5)  # Range [-50%, +50%] → [0.25, 0.75]
        forecast_score = max(0.25, min(0.90, forecast_score))
        scores.append(forecast_score)
        reasons['forecast'] = f"30-day forecast {forecasted_price:.0f}/qtl ({forecast_diff:+.1%})"

        fitness = np.mean(scores)
        return fitness, reasons

    @staticmethod
    def compute_weather_fitness(
        imd_forecast: List[Dict[str, Any]],
        crop: Dict[str, Any]
    ) -> Tuple[float, Dict[str, str]]:
        """
        Evaluate weather risk over next 5 days.

        Returns: (fitness_score 0-1, explanation)
        """
        reasons = {}

        if not imd_forecast or len(imd_forecast) == 0:
            return 0.75, {'forecast': 'No IMD forecast available; using neutral score'}

        risk_penalty = 0.0
        rainfall_events = 0
        high_temp_days = 0

        for day in imd_forecast[:5]:
            # High temperature penalty
            t_max = day.get('t_max_c', 25)
            if t_max > 38:
                risk_penalty += 0.08
                high_temp_days += 1

            # Heavy rainfall = postpone watering, but not necessarily bad for crop
            rain_prob = day.get('rain_prob_percent', 0) / 100.0
            if rain_prob > 0.6:
                rainfall_events += 1
                # For rain-dependent crops (rice, cotton), this is positive
                if crop.get('yield', 0) > 50:  # High water-need crop
                    risk_penalty -= 0.03  # Slight bonus
                else:
                    risk_penalty += 0.05  # Penalty for dry crops

        risk_penalty = max(-0.15, min(0.40, risk_penalty))  # Clamp
        weather_score = max(0.3, 1.0 - risk_penalty)
        reasons['weather'] = f"{high_temp_days} hot days, {rainfall_events} rain events; risk penalty {risk_penalty:+.2f}"

        return weather_score, reasons

    @staticmethod
    def compute_water_fitness(
        crop: Dict[str, Any],
        water_available_m3: float,
        imd_rainfall_forecast_mm: float,
        soil_current_vwc: float
    ) -> Tuple[float, Dict[str, str]]:
        """
        Evaluate water availability and requirement match.

        Returns: (fitness_score 0-1, explanation)
        """
        reasons = {}

        # Crop water requirement (mm, ~150 days season)
        kc = crop.get('kc', 1.0)
        ref_et_mm_day = 5.0  # Reference ET in mm/day (typical)
        season_days = 120  # Average season length
        season_water_req_mm = kc * ref_et_mm_day * season_days
        season_water_req_m3_ha = season_water_req_mm / 1000.0 * 10000  # Convert mm to m³/ha

        # Assume 1 ha (can be adjusted)
        available_with_forecast = water_available_m3 + (imd_rainfall_forecast_mm / 1000.0 * 10000)

        water_ratio = available_with_forecast / season_water_req_m3_ha if season_water_req_m3_ha > 0 else 1.0

        # Optimal is 1.0-1.3x requirement
        if 0.8 <= water_ratio <= 1.3:
            water_score = min(1.0, water_ratio)
        elif water_ratio < 0.8:
            water_score = max(0.1, water_ratio)  # Severe deficit
        else:
            water_score = 0.9  # Abundance is OK but not ideal (waterlogging risk)

        reasons['water'] = f"Available {available_with_forecast:.0f} m³/ha vs requirement {season_water_req_m3_ha:.0f} (ratio {water_ratio:.2f})"

        return water_score, reasons

    def evaluate_all_crops(
        self,
        soil_agg: SoilAggregate,
        soil_npk: List[float],
        mandi_prices: Dict[str, Any],
        predicted_yields: Dict[str, float],
        forecasted_prices: Dict[str, float],
        imd_forecast: List[Dict[str, Any]],
        water_available_m3: float = 25000.0,
        land_ha: float = 1.0
    ) -> List[CropFitness]:
        """
        Evaluate and rank all crops based on soil + market + weather.

        Returns: List of CropFitness objects, sorted by composite_score (best first)
        """
        results = []

        for crop_key, crop_info in self.crops_db.items():
            # Hard filter: agronomic feasibility
            ph_min, ph_max = crop_info.get('ph_range', [5.5, 7.5])
            soil_ph = 6.5  # TODO: add pH sensor
            salinity_limit = crop_info.get('salinity_limit', 2000)

            rejection = None
            if not (ph_min <= soil_ph <= ph_max):
                rejection = f"Soil pH {soil_ph} outside viable range ({ph_min}-{ph_max})"
            elif soil_agg.ec_mean > salinity_limit:
                rejection = f"Soil salinity {soil_agg.ec_mean:.0f} ppm exceeds tolerance ({salinity_limit} ppm)"

            if rejection:
                results.append(CropFitness(
                    crop_key=crop_key,
                    crop_name=crop_info.get('name', crop_key),
                    soil_fitness=0.0,
                    agronomic_fitness=0.0,
                    market_fitness=0.0,
                    weather_fitness=0.0,
                    water_fitness=0.0,
                    confidence=0.0,
                    composite_score=-999,
                    predicted_yield_qtl_ha=0.0,
                    projected_price_rs_qtl=0.0,
                    expected_profit_rs_ha=-999999,
                    rejection_reason=rejection,
                    factors_explanation={}
                ))
                continue

            # Compute fitness across all factors
            soil_fitness, soil_reasons = self.compute_soil_fitness(crop_info, soil_agg)

            predicted_yield = predicted_yields.get(crop_key, crop_info.get('yield', 30.0))
            agronomic_fitness, agro_reasons = self.compute_agronomic_fitness(crop_info, soil_npk, predicted_yield)

            # Market data
            current_price = mandi_prices.get(crop_key.lower(), {}).get('modal_price', crop_info.get('mandi_price', 2500))
            forecasted_price = forecasted_prices.get(crop_key, current_price)
            price_trend = ((forecasted_price - current_price) / current_price * 100) if current_price > 0 else 0

            market_fitness, market_reasons = self.compute_market_fitness(crop_info, current_price, forecasted_price, price_trend)

            weather_fitness, weather_reasons = self.compute_weather_fitness(imd_forecast, crop_info)

            rainfall_forecast_mm = sum([d.get('rain_volume_mm', 0) for d in imd_forecast[:5]])
            water_fitness, water_reasons = self.compute_water_fitness(
                crop_info, water_available_m3, rainfall_forecast_mm, soil_agg.vwc_mean
            )

            # Weighted composite score
            composite = (
                self.weights['soil'] * soil_fitness +
                self.weights['agronomic'] * agronomic_fitness +
                self.weights['market'] * market_fitness +
                self.weights['weather'] * weather_fitness +
                self.weights['water'] * water_fitness
            )

            # Confidence: average of all factors
            avg_fitness = np.mean([soil_fitness, agronomic_fitness, market_fitness, weather_fitness, water_fitness])
            confidence = avg_fitness

            # Expected profit (simplified)
            cost_ha = crop_info.get('seeds', 3000) + crop_info.get('fertilizer', 5000) + crop_info.get('labor', 10000)
            revenue_ha = predicted_yield * current_price
            profit_ha = revenue_ha - cost_ha

            all_reasons = {
                **soil_reasons,
                **agro_reasons,
                **market_reasons,
                **weather_reasons,
                **water_reasons
            }

            results.append(CropFitness(
                crop_key=crop_key,
                crop_name=crop_info.get('name', crop_key),
                soil_fitness=soil_fitness,
                agronomic_fitness=agronomic_fitness,
                market_fitness=market_fitness,
                weather_fitness=weather_fitness,
                water_fitness=water_fitness,
                confidence=confidence,
                composite_score=composite,
                predicted_yield_qtl_ha=predicted_yield,
                projected_price_rs_qtl=current_price,
                expected_profit_rs_ha=profit_ha,
                rejection_reason=None,
                factors_explanation=all_reasons
            ))

        # Sort by composite_score (best first)
        results.sort(key=lambda x: x.composite_score, reverse=True)
        return results


# Example usage
if __name__ == "__main__":
    from astra_backend import CROP_AGMARKNET_DATABASE

    # Mock soil aggregate from a 7-day window
    mock_soil = SoilAggregate(
        window_days=7,
        num_readings=336,  # 7 days * 48 readings (30-min intervals)
        vwc_mean=42.5,
        vwc_std=8.3,
        vwc_min=28.0,
        vwc_max=62.0,
        temp_mean=24.3,
        temp_std=4.1,
        temp_min=18.5,
        temp_max=32.1,
        ec_mean=950.0,
        ec_std=120.0,
        ec_min=780.0,
        ec_max=1200.0,
        dry_down_rate_pct_per_day=0.8,
        temporal_stability=0.85,
        last_reading_timestamp=None
    )

    mock_mandi = {
        'wheat': {'modal_price': 2400},
        'rice': {'modal_price': 2200},
        'cotton': {'modal_price': 6500},
    }

    mock_yields = {k: v.get('yield', 30) for k, v in CROP_AGMARKNET_DATABASE.items()}
    mock_prices = {k: v.get('mandi_price', 2500) for k, v in CROP_AGMARKNET_DATABASE.items()}

    mock_forecast = [
        {'day_name': 'Day 1', 't_max_c': 32, 'rain_prob_percent': 20, 'rain_volume_mm': 0},
        {'day_name': 'Day 2', 't_max_c': 34, 'rain_prob_percent': 10, 'rain_volume_mm': 0},
        {'day_name': 'Day 3', 't_max_c': 28, 'rain_prob_percent': 60, 'rain_volume_mm': 15},
        {'day_name': 'Day 4', 't_max_c': 26, 'rain_prob_percent': 70, 'rain_volume_mm': 20},
        {'day_name': 'Day 5', 't_max_c': 25, 'rain_prob_percent': 40, 'rain_volume_mm': 5},
    ]

    optimizer = RealCropOptimizer(CROP_AGMARKNET_DATABASE)
    results = optimizer.evaluate_all_crops(
        soil_agg=mock_soil,
        soil_npk=[85.0, 42.0, 38.0],
        mandi_prices=mock_mandi,
        predicted_yields=mock_yields,
        forecasted_prices=mock_prices,
        imd_forecast=mock_forecast,
        water_available_m3=25000.0,
        land_ha=1.0
    )

    print("\n" + "="*80)
    print("TOP 5 CROP RECOMMENDATIONS")
    print("="*80)
    for i, result in enumerate(results[:5], 1):
        if result.rejection_reason:
            print(f"\n{i}. {result.crop_name} [REJECTED]")
            print(f"   Reason: {result.rejection_reason}")
        else:
            print(f"\n{i}. {result.crop_name}")
            print(f"   Composite Score: {result.composite_score:.3f} | Confidence: {result.confidence:.1%}")
            print(f"   Factors: Soil {result.soil_fitness:.2f} | Agro {result.agronomic_fitness:.2f} | Market {result.market_fitness:.2f} | Weather {result.weather_fitness:.2f} | Water {result.water_fitness:.2f}")
            print(f"   Yield: {result.predicted_yield_qtl_ha:.1f} qtl/ha | Price: ₹{result.projected_price_rs_qtl:.0f} | Profit: ₹{result.expected_profit_rs_ha:.0f}")
            for factor, explanation in result.factors_explanation.items():
                print(f"   • {explanation}")
