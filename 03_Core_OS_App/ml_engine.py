import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split, GridSearchCV
from sklearn.metrics import mean_squared_error, r2_score
from statsmodels.tsa.arima.model import ARIMA
import warnings
import math
import os
import joblib
import argparse
import threading

warnings.filterwarnings("ignore")

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
MODELS_DIR = os.path.join(os.path.dirname(__file__), "models")

class YieldPredictor:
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
        print("\n[ML Pipeline] Starting Yield Predictor Pipeline...")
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
    def __init__(self, crops_db, live_mandi_prices, force_train=False):
        self.crops_db = crops_db
        self.live_mandi_prices = live_mandi_prices
        self.mandi_lower = {k.lower(): v for k, v in (live_mandi_prices or {}).items()}
        self.forecasts = {}
        
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(MODELS_DIR, exist_ok=True)
        
        if force_train:
            self._train_all()
        else:
            self._load_or_train()

    def _generate_synthetic_data(self, crop_key, base_price, days=1500):
        t = np.arange(days)
        seasonality = np.sin(2 * np.pi * t / 365) * (base_price * 0.1)
        trend = t * (base_price * 0.0001)
        noise = np.random.normal(0, base_price * 0.02, days)
        
        series = base_price + seasonality + trend + noise
        series = np.clip(series, 100, None)
        
        dates = pd.date_range(end=pd.Timestamp.today(), periods=days)
        df = pd.DataFrame({'date': dates, 'price': series})
        
        csv_path = os.path.join(DATA_DIR, f"{crop_key}_price_data.csv")
        df.to_csv(csv_path, index=False)
        return series

    def _train_all(self):
        print("\n[ML Pipeline] Starting ARIMA Price Forecaster Pipeline...")
        for crop_key, info in self.crops_db.items():
            print(f"  -> Processing {crop_key}...")
            price_info = None
            for alias in [crop_key, info['name'].split('(')[0].strip(), crop_key.title()]:
                price_info = self.mandi_lower.get(alias.lower())
                if price_info: break
                
            base_price = price_info['modal_price'] if price_info else info['mandi_price']
            series = self._generate_synthetic_data(crop_key, base_price)
            
            try:
                # Train ARIMA model
                model = ARIMA(series[-200:], order=(1,1,1))
                fit_model = model.fit()
                
                # Forecast 30 days into the future
                forecast = fit_model.forecast(steps=30)
                if hasattr(forecast, 'iloc'):
                    forecast = forecast.iloc[-1]
                elif hasattr(forecast, '__getitem__'):
                    forecast = forecast[-1]
                    
                # Save the trained model
                model_path = os.path.join(MODELS_DIR, f"{crop_key}_price_arima.pkl")
                joblib.dump(fit_model, model_path)
                
                self.forecasts[crop_key] = max(float(forecast), 100.0)
                print(f"     [Metrics] Base Price: {base_price:.2f}, 30-Day Forecast: {self.forecasts[crop_key]:.2f}")
            except Exception as e:
                print(f"     [ML Warning] ARIMA failed for {crop_key}: {e}")
                self.forecasts[crop_key] = base_price * 1.05
                
        print("[ML Pipeline] Price Forecasters trained and saved successfully.\n")

    def _load_or_train(self):
        # Time series models often need to be refitted with the latest data,
        # but for this offline cache we will just load the model and forecast from its last state,
        # unless forced to retrain.
        all_loaded = True
        for crop_key, info in self.crops_db.items():
            model_path = os.path.join(MODELS_DIR, f"{crop_key}_price_arima.pkl")
            if os.path.exists(model_path):
                fit_model = joblib.load(model_path)
                forecast = fit_model.forecast(steps=30)
                if hasattr(forecast, 'iloc'):
                    forecast = forecast.iloc[-1]
                elif hasattr(forecast, '__getitem__'):
                    forecast = forecast[-1]
                self.forecasts[crop_key] = max(float(forecast), 100.0)
            else:
                all_loaded = False
                break
                
        if not all_loaded:
            print("[ML Pipeline] ARIMA Models missing on disk. Forcing retrain...")
            self._train_all()
        else:
            print("[ML Pipeline] Loaded existing ARIMA Forecasters from disk.")

    def predict_price(self, crop_key):
        return self.forecasts.get(crop_key, float(self.crops_db.get(crop_key, {}).get("mandi_price", 0)))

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
    parser.add_argument("--train", action="store_true", help="Force retrain all models and regenerate synthetic data.")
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
