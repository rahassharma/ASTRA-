import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split, GridSearchCV
from sklearn.metrics import mean_squared_error, r2_score
import warnings
import math
import os
import joblib
import argparse
import threading
import json

import price_model

warnings.filterwarnings("ignore")

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
MODELS_DIR = os.path.join(os.path.dirname(__file__), "models")

class YieldPredictor:
    """ILLUSTRATIVE ONLY: a Random Forest fitted to generated numbers, not harvest records.

    No public Indian dataset pairs plot-level soil N, P, K gaps and weather with the
    yield that followed, which is what this model takes as input. Its R2 measures how
    well it recovers our own formula and says nothing about real-world accuracy.
    """
    STATUS = 'illustrative'

    def __init__(self, crops_db, force_train=False):
        self.crops_db = crops_db
        self.models = {}
        
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(MODELS_DIR, exist_ok=True)
        
        if force_train:
            self._train_all()
        else:
            self._load_or_train()

    def _generate_synthetic_data(self, crop_key, info, n_samples=2000):
        # NOTE: honesty comment (not a functional change) -- this training data is synthetic,
        # generated around the baseline agronomic figures in CROP_AGMARKNET_DATABASE, not
        # measured field data. The Random Forest learns the *shape* of NPK/weather response
        # around that baseline; it is not trained on real yield records.
        opt_n, opt_p, opt_k = info.get("npk_opt", [100, 50, 50])
        base_yield = info["yield"]
        
        n_gap = np.random.uniform(0, opt_n, n_samples)
        p_gap = np.random.uniform(0, opt_p, n_samples)
        k_gap = np.random.uniform(0, opt_k, n_samples)
        
        max_temp = np.random.uniform(20, 45, n_samples)
        rain_vol = np.random.uniform(0, 100, n_samples)
        
        npk_penalty = (n_gap / max(1, opt_n)) * 0.15 + (p_gap / max(1, opt_p)) * 0.10 + (k_gap / max(1, opt_k)) * 0.05
        temp_penalty = np.where(max_temp > 38, (max_temp - 38) * 0.05, 0)
        rain_penalty = np.where(rain_vol > 40, (rain_vol - 40) * 0.002, 0)
        
        total_penalty = np.clip(npk_penalty + temp_penalty + rain_penalty, 0, 0.9)
        
        y = base_yield * (1.0 - total_penalty)
        y += np.random.normal(0, base_yield * 0.02, n_samples)
        
        df = pd.DataFrame({
            'n_gap': n_gap,
            'p_gap': p_gap,
            'k_gap': k_gap,
            'max_temp': max_temp,
            'rain_vol': rain_vol,
            'yield': y
        })
        
        csv_path = os.path.join(DATA_DIR, f"{crop_key}_yield_data.csv")
        df.to_csv(csv_path, index=False)
        return df

    def _train_all(self):
        print("\n[ML Pipeline] Starting Yield Predictor Pipeline (illustrative: generated data)...")
        for crop_key, info in self.crops_db.items():
            print(f"  -> Processing {crop_key}...")
            
            # 1. Data Generation
            df = self._generate_synthetic_data(crop_key, info)
            X = df[['n_gap', 'p_gap', 'k_gap', 'max_temp', 'rain_vol']]
            y = df['yield']
            
            # 2. Train/Test Split
            X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
            
            # 3. Hyperparameter Tuning
            param_grid = {
                'n_estimators': [20, 50],
                'max_depth': [5, 10, None]
            }
            grid_search = GridSearchCV(RandomForestRegressor(random_state=42), param_grid, cv=3, scoring='r2')
            grid_search.fit(X_train, y_train)
            
            best_model = grid_search.best_estimator_
            
            # 4. Evaluation
            y_pred = best_model.predict(X_test)
            rmse = math.sqrt(mean_squared_error(y_test, y_pred))
            r2 = r2_score(y_test, y_pred)
            print(f"     [Metrics] RMSE: {rmse:.2f}, R2: {r2:.3f}, Best Params: {grid_search.best_params_}")
            
            # 5. Save Model
            self.models[crop_key] = best_model
            model_path = os.path.join(MODELS_DIR, f"{crop_key}_yield_rf.pkl")
            joblib.dump(best_model, model_path)
            
        print("[ML Pipeline] Yield Predictors trained and saved successfully.\n")

    def _load_or_train(self):
        all_loaded = True
        for crop_key in self.crops_db.keys():
            model_path = os.path.join(MODELS_DIR, f"{crop_key}_yield_rf.pkl")
            if os.path.exists(model_path):
                self.models[crop_key] = joblib.load(model_path)
            else:
                all_loaded = False
                break
                
        if not all_loaded:
            print("[ML Pipeline] Models missing on disk. Forcing retrain...")
            self._train_all()
        else:
            print("[ML Pipeline] Loaded existing Yield Predictors from disk.")

    def predict_yield(self, crop_key, soil_npk, imd_forecast):
        if crop_key not in self.models:
            return self.crops_db.get(crop_key, {}).get("yield", 0)
            
        info = self.crops_db[crop_key]
        opt_n, opt_p, opt_k = info.get("npk_opt", [100, 50, 50])
        cur_n, cur_p, cur_k = soil_npk
        
        n_gap = max(0, opt_n - cur_n)
        p_gap = max(0, opt_p - cur_p)
        k_gap = max(0, opt_k - cur_k)
        
        max_temp = 25
        rain_vol = 0
        if imd_forecast:
            max_temp = max([float(day.get('t_max_c', 25)) for day in imd_forecast] + [25])
            rain_vol = sum([float(day.get('rain_volume_mm', 0)) for day in imd_forecast])
            
        X = pd.DataFrame([{
            'n_gap': n_gap, 'p_gap': p_gap, 'k_gap': k_gap,
            'max_temp': max_temp, 'rain_vol': rain_vol
        }])
        
        pred_yield = self.models[crop_key].predict(X)[0]
        return max(0, float(pred_yield))

class PriceForecaster:
    """Serves four-week-ahead forecasts fitted on recorded mandi prices by price_model.py."""
    def __init__(self, crops_db, live_mandi_prices=None, force_train=False):
        self.crops_db = crops_db
        if force_train:
            self._train_all()
        path = os.path.join(MODELS_DIR, price_model.FORECAST_FILE)
        try:
            with open(path, encoding='utf-8') as f:
                self.forecasts = json.load(f)['crops']
        except FileNotFoundError:
            print("[ML Pipeline] No price forecasts on disk; using baseline prices. Run: python price_model.py --train")
            self.forecasts = {}

    def _train_all(self):
        report = price_model.evaluate(self.crops_db)
        price_model._write(price_model.REPORT_FILE, report)
        price_model._write(price_model.FORECAST_FILE, price_model.train(report))

    def details(self, crop_key):
        """{forecast, method, last_price, as_of}, or None for a crop without recorded history."""
        return self.forecasts.get(crop_key)

    def predict_price(self, crop_key):
        found = self.details(crop_key)
        return found['forecast'] if found else float(self.crops_db.get(crop_key, {}).get("mandi_price", 0))

_YIELD_PREDICTOR = None
_PRICE_FORECASTER = None
_YIELD_LOCK = threading.Lock()
_PRICE_LOCK = threading.Lock()

def get_yield_predictor(crops_db, force_train=False):
    global _YIELD_PREDICTOR
    with _YIELD_LOCK:
        if _YIELD_PREDICTOR is None or force_train:
            _YIELD_PREDICTOR = YieldPredictor(crops_db, force_train)
        return _YIELD_PREDICTOR

def get_price_forecaster(crops_db, live_mandi_prices, force_train=False):
    global _PRICE_FORECASTER
    with _PRICE_LOCK:
        if _PRICE_FORECASTER is None or force_train:
            _PRICE_FORECASTER = PriceForecaster(crops_db, live_mandi_prices, force_train)
        return _PRICE_FORECASTER

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ASTRA Machine Learning Engine")
    parser.add_argument("--train", action="store_true", help="Retrain the illustrative yield model on generated data and the price model on recorded mandi prices.")
    args = parser.parse_args()

    if args.train:
        # Import DB just for CLI training
        from astra_backend import CROP_AGMARKNET_DATABASE
        print("\n=======================================================")
        print("  ASTRA ML Pipeline Initialization (CLI)")
        print("=======================================================")
        get_yield_predictor(CROP_AGMARKNET_DATABASE, force_train=True)
        get_price_forecaster(CROP_AGMARKNET_DATABASE, {}, force_train=True)
        print("=======================================================")
        print("  All Models Generated and Serialized successfully.")
        print("=======================================================\n")
    else:
        print("Usage: python3 ml_engine.py --train")
