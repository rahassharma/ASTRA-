#!/usr/bin/env python3
"""
===================================================================================
ASTRA Backend v2.0 API Extensions
New Endpoints for Crop Optimization + Soil Time-Series + i18n
===================================================================================
Integrates crop_optimizer, soil_time_series, and i18n_manager
Add these endpoints to MasterASTRABackendHandler.do_POST()
Author: ASTRA v2.0 | NCSC 2026-27
===================================================================================
"""

import json
import os
import time
from typing import Dict, Any, Optional
from datetime import datetime

# Import new modules
from crop_optimizer import RealCropOptimizer, SoilAggregate
from soil_time_series import SoilTimeSeriesDB, SoilReading, SoilAggregator
from i18n_manager import get_i18n, t


class ASTRABackendV2:
    """Extended backend API handler for v2.0 features."""

    def __init__(self, crops_db: Dict[str, Any]):
        self.crops_db = crops_db
        self.optimizer = RealCropOptimizer(crops_db)
        self.soil_db = SoilTimeSeriesDB("soil_data")
        self.i18n = get_i18n()

    def handle_post_soil_collect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        POST /api/v2/soil/collect
        Store a single soil sensor reading.

        Payload:
        {
            "vwc_percent": 42.5,
            "soil_temp_c": 24.3,
            "ec_ppm": 950,
            "air_temp_c": 28.0,
            "humidity_percent": 62.0,
            "light_lux": 45000,
            "timestamp_unix": 1234567890  (optional, uses current time if omitted)
        }
        """
        try:
            timestamp = int(payload.get('timestamp_unix', time.time()))
            reading = SoilReading(
                timestamp_unix=timestamp,
                vwc_percent=float(payload.get('vwc_percent', 42.0)),
                soil_temp_c=float(payload.get('soil_temp_c', 24.0)),
                ec_ppm=float(payload.get('ec_ppm', 900.0)),
                air_temp_c=float(payload.get('air_temp_c')),
                humidity_percent=float(payload.get('humidity_percent')),
                light_lux=float(payload.get('light_lux'))
            )

            success = self.soil_db.add_reading(reading)

            if success:
                return {
                    'status': 'SUCCESS',
                    'message': 'Reading stored',
                    'timestamp': timestamp,
                    'reading': {
                        'vwc': reading.vwc_percent,
                        'temp': reading.soil_temp_c,
                        'ec': reading.ec_ppm
                    }
                }
            else:
                return {'status': 'ERROR', 'message': 'Failed to store reading'}
        except Exception as e:
            return {'status': 'ERROR', 'message': str(e)}

    def handle_post_soil_timeseries(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        GET /api/v2/soil/time-series?days=N&lang=en
        Retrieve aggregated soil statistics for the past N days.

        Query params:
            days: 1-7 (default 7)
            lang: Language code for i18n strings

        Returns: Aggregated statistics + quality check
        """
        try:
            days = int(payload.get('days', 7))
            days = max(1, min(7, days))  # Clamp to 1-7
            lang = payload.get('lang', 'en')

            readings = self.soil_db.get_readings_for_window(days)

            if not readings:
                return {
                    'status': 'INCOMPLETE',
                    'message': t('dashboard.no_data', lang),
                    'readings_count': 0,
                    'window_days': days
                }

            # Aggregate
            agg = SoilAggregator.aggregate(readings)
            is_valid, quality_msg = SoilAggregator.quality_check(readings, days)

            return {
                'status': 'SUCCESS',
                'data_quality': 'VALID' if is_valid else 'INCOMPLETE',
                'quality_message': quality_msg,
                'window_days': days,
                'readings_count': len(readings),
                'aggregates': agg,
                'first_reading_time': datetime.fromtimestamp(readings[0].timestamp_unix).isoformat(),
                'last_reading_time': datetime.fromtimestamp(readings[-1].timestamp_unix).isoformat()
            }
        except Exception as e:
            return {'status': 'ERROR', 'message': str(e)}

    def handle_post_crops_recommend(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        POST /api/v2/crops/recommend
        Get ranked crop recommendations based on soil + market + weather.

        Payload:
        {
            "days": 7,  # Soil observation window (1-7)
            "water_available_m3": 25000,
            "land_ha": 1.0,
            "lang": "en",  # Language for i18n
            "soil_npk": [80, 40, 40],  # Optional: current NPK levels
            "region_state": "Jammu and Kashmir",
            "region_district": "Jammu",
            "imd_forecast": [...]  # Optional: pass IMD forecast, or will fetch
        }
        """
        try:
            lang = payload.get('lang', 'en')
            days = int(payload.get('days', 7))
            days = max(1, min(7, days))

            # Fetch soil aggregates
            readings = self.soil_db.get_readings_for_window(days)

            if not readings or len(readings) < (days * 48 * 0.5):  # < 50% data
                return {
                    'status': 'INCOMPLETE',
                    'message': t('dashboard.no_data', lang),
                    'recommendations': []
                }

            # Create SoilAggregate from readings
            agg_dict = SoilAggregator.aggregate(readings)
            soil_agg = SoilAggregate(
                window_days=agg_dict['window_days'],
                num_readings=agg_dict['num_readings'],
                vwc_mean=agg_dict['vwc']['mean'],
                vwc_std=agg_dict['vwc']['std'],
                vwc_min=agg_dict['vwc']['min'],
                vwc_max=agg_dict['vwc']['max'],
                temp_mean=agg_dict['temp']['mean'],
                temp_std=agg_dict['temp']['std'],
                temp_min=agg_dict['temp']['min'],
                temp_max=agg_dict['temp']['max'],
                ec_mean=agg_dict['ec']['mean'],
                ec_std=agg_dict['ec']['std'],
                ec_min=agg_dict['ec']['min'],
                ec_max=agg_dict['ec']['max'],
                dry_down_rate_pct_per_day=agg_dict['dry_down_rate_pct_per_day'],
                temporal_stability=agg_dict['temporal_stability'],
                last_reading_timestamp=readings[-1].timestamp_unix if readings else None
            )

            # Get market data
            region_state = payload.get('region_state', '')
            region_district = payload.get('region_district', '')
            mandi_prices = get_all_district_mandi_prices(region_state, region_district)  # Reuse from astra_backend

            # Mock predictions (would come from ml_engine in real scenario)
            predicted_yields = {k: v.get('yield', 30) for k, v in self.crops_db.items()}
            forecasted_prices = {k: v.get('mandi_price', 2500) for k, v in self.crops_db.items()}

            # IMD forecast (would come from IMD API in real scenario)
            imd_forecast = payload.get('imd_forecast', [
                {'day_name': 'Day 1', 't_max_c': 32, 'rain_prob_percent': 20, 'rain_volume_mm': 0}
            ])

            soil_npk = payload.get('soil_npk', [80.0, 40.0, 40.0])
            water_m3 = float(payload.get('water_available_m3', 25000.0))
            land_ha = float(payload.get('land_ha', 1.0))

            # Run optimizer
            results = self.optimizer.evaluate_all_crops(
                soil_agg=soil_agg,
                soil_npk=soil_npk,
                mandi_prices=mandi_prices,
                predicted_yields=predicted_yields,
                forecasted_prices=forecasted_prices,
                imd_forecast=imd_forecast,
                water_available_m3=water_m3,
                land_ha=land_ha
            )

            # Format results for API response (top 5)
            top_recommendations = []
            for i, result in enumerate(results[:5]):
                if result.rejection_reason:
                    top_recommendations.append({
                        'rank': i + 1,
                        'crop_name': result.crop_name,
                        'status': 'REJECTED',
                        'reason': result.rejection_reason
                    })
                else:
                    top_recommendations.append({
                        'rank': i + 1,
                        'crop_key': result.crop_key,
                        'crop_name': result.crop_name,
                        'score': round(result.composite_score, 3),
                        'confidence': round(result.confidence, 2),
                        'predicted_yield_qtl_ha': round(result.predicted_yield_qtl_ha, 1),
                        'market_price_rs_qtl': round(result.projected_price_rs_qtl, 0),
                        'expected_profit_rs_ha': round(result.expected_profit_rs_ha, 0),
                        'factors': {
                            'soil_fitness': round(result.soil_fitness, 2),
                            'agronomic_fitness': round(result.agronomic_fitness, 2),
                            'market_fitness': round(result.market_fitness, 2),
                            'weather_fitness': round(result.weather_fitness, 2),
                            'water_fitness': round(result.water_fitness, 2)
                        },
                        'explanation': result.factors_explanation
                    })

            return {
                'status': 'SUCCESS',
                'timestamp': time.time(),
                'soil_window_days': days,
                'soil_statistics': {
                    'vwc_mean': round(soil_agg.vwc_mean, 1),
                    'vwc_std': round(soil_agg.vwc_std, 1),
                    'temp_mean': round(soil_agg.temp_mean, 1),
                    'ec_mean': round(soil_agg.ec_mean, 0),
                    'stability_score': round(soil_agg.temporal_stability, 2)
                },
                'recommendations': top_recommendations,
                'language': lang
            }
        except Exception as e:
            return {'status': 'ERROR', 'message': str(e), 'error_trace': str(e)}

    def handle_get_languages(self, lang: Optional[str] = None) -> Dict[str, Any]:
        """
        GET /api/v2/languages
        Get all supported languages and their display names.

        Query param:
            lang: Display names in this language (default: English)
        """
        try:
            all_langs = self.i18n.get_all_languages(lang)
            rtl_langs = {code: self.i18n.is_rtl(code) for code in all_langs.keys()}

            return {
                'status': 'SUCCESS',
                'languages': all_langs,
                'rtl_languages': rtl_langs,
                'total_count': len(all_langs)
            }
        except Exception as e:
            return {'status': 'ERROR', 'message': str(e)}

    def handle_get_translations(self, lang: str) -> Dict[str, Any]:
        """
        GET /api/v2/translations/{lang}
        Get all UI translations for a specific language.

        Params:
            lang: Language code (e.g., 'hi', 'en')
        """
        try:
            translations = self.i18n.get_all_for_lang(lang)
            is_rtl = self.i18n.is_rtl(lang)

            return {
                'status': 'SUCCESS',
                'language': lang,
                'direction': 'rtl' if is_rtl else 'ltr',
                'translations': translations,
                'count': len(translations)
            }
        except Exception as e:
            return {'status': 'ERROR', 'message': str(e)}


# Helper function (reuse from astra_backend.py)
def get_all_district_mandi_prices(state: str, district: str) -> Dict[str, Any]:
    """Fetch all commodity prices for a district from data.gov.in API."""
    # Import from main backend
    try:
        from astra_backend import get_all_district_mandi_prices as get_prices
        return get_prices(state, district)
    except:
        return {}


# Usage in MasterASTRABackendHandler
"""
Add to do_POST() method:

# Initialize v2 API handler
if not hasattr(self, 'astra_v2'):
    self.astra_v2 = ASTRABackendV2(CROP_AGMARKNET_DATABASE)

# Route v2 endpoints
if parsed_path == '/api/v2/soil/collect':
    res = self.astra_v2.handle_post_soil_collect(payload)
elif parsed_path == '/api/v2/soil/time-series':
    res = self.astra_v2.handle_post_soil_timeseries(payload)
elif parsed_path == '/api/v2/crops/recommend':
    res = self.astra_v2.handle_post_crops_recommend(payload)

# Route v2 GET endpoints (add to do_GET() method)
elif path == '/api/v2/languages':
    res = self.astra_v2.handle_get_languages(urllib.parse.parse_qs(parsed.query).get('lang', ['en'])[0])
elif path.startswith('/api/v2/translations/'):
    lang = path.split('/')[-1]
    res = self.astra_v2.handle_get_translations(lang)
"""
