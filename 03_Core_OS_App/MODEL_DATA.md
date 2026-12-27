# Where the model data comes from, and how good the models are

## Price model: recorded mandi prices

**In short: the trained models do not reliably beat simply using today's price.**
Four weeks ahead, on dates from 22 January 2025 onwards that were not used to
choose the model, the average error was 7.15% for the served models and 7.20%
for today's price. That small edge comes almost entirely from tomato, and the served
model was better for only 3 of 15 crops. Judged on the prices of single markets, which is
what a farmer actually sells at, today's price was better: 12.91% against 13.21%.

Do not describe the forecast as more accurate than the current price.

| Crop | Today's price | ARIMA | Ridge | Served (chosen on validation) | Served error | Single markets: today | Single markets: served |
|---|---|---|---|---|---|---|---|
| wheat | 2.38 | 2.31 | 2.31 | ridge | 2.31 | 4.04 | 4.17 |
| rice | 1.66 | 1.70 | 2.03 | arima | 1.70 | 4.53 | 4.62 |
| cotton | 3.18 | 3.17 | 3.37 | today | 3.18 | 5.90 | 5.90 |
| tomato | 23.07 | 21.63 | 18.32 | ridge | 18.32 | 41.68 | 42.42 |
| maize | 4.39 | 4.49 | 4.26 | arima | 4.49 | 7.53 | 7.66 |
| potato | 7.68 | 7.92 | 8.54 | ridge | 8.54 | 20.53 | 21.04 |
| mustard | 3.41 | 3.40 | 2.97 | today | 3.41 | 4.36 | 4.36 |
| gram | 3.45 | 3.52 | 3.75 | today | 3.45 | 5.61 | 5.61 |
| groundnut | 4.46 | 4.50 | 4.68 | today | 4.46 | 9.53 | 9.53 |
| soybean | 6.53 | 6.65 | 6.52 | today | 6.53 | 8.65 | 8.65 |
| onion | 13.98 | 13.83 | 16.18 | ridge | 16.18 | 23.19 | 25.18 |
| garlic | 12.76 | 12.82 | 13.74 | ridge | 13.74 | 29.30 | 29.76 |
| chilli | 10.24 | 9.16 | 9.47 | today | 10.24 | 11.17 | 11.17 |
| bajra | 3.92 | 3.92 | 4.08 | ridge | 4.08 | 6.02 | 6.13 |
| jowar | 6.95 | 6.68 | 6.48 | arima | 6.68 | 11.56 | 11.97 |
| **Mean** | **7.20** | **7.05** | **7.11** | | **7.15** | **12.91** | **13.21** |

All figures are mean absolute percentage errors; lower is better.

### Reproduce it

No key or network is needed, because the weekly prices are committed:

    pip install -r requirements.txt
    python price_model.py --evaluate

`test_price_model.py` also recomputes the today and ridge errors from the committed
data and fails if `models/price_evaluation.json` disagrees.

### Method

- **Forecast:** the price four weeks ahead, made every week using only prices known that week.
- **Methods:** today's price; ARIMA(1,1,1), the specification ASTRA already used; and a
  ridge regression on recent changes, season and last year's movement.
- **Periods:** each crop's method is chosen on September 2023 to December 2024 and
  scored on January 2025 to December 2026 (97 weekly forecasts per crop, which overlap
  and so are not 97 independent tests).
- **Served forecast:** used by the planner only when the farmer's district has no live price.
  Validation picks the method per crop, and it may pick today's price.

### Source and terms

Attribution statement, in the form the licence asks for:

> Directorate of Marketing and Inspection (DMI), Ministry of Agriculture and Farmers
> Welfare, 2023, Variety-wise Daily Market Prices Data of Commodity, Open Government
> Data Platform India, 19/09 (updated daily; downloaded 27/12/2026),
> https://www.data.gov.in/resource/variety-wise-daily-market-prices-data-commodity.
> Published under Government Open Data License - India:
> https://www.data.gov.in/sites/default/files/Gazette_Notification_OGDL.pdf

The licence allows use, adaptation and publication, commercial or not, worldwide and
without charge. It requires the attribution above, forbids suggesting that the provider
endorses ASTRA, and gives no warranty. Keep this statement wherever the data goes.

### What was done to the data

- Wednesdays only, 2 January 2019 to 23 December 2026. The full set has about 84 million rows.
- For each crop, up to 60 markets that reported regularly before 30 June 2023, at most 8
  per state. A week's price is the median over those markets. A market that misses a week keeps
  its last price for up to three weeks. Each market's prices are in `data/mandi_panel/`.
- Prices are Rs per quintal. Varieties and grades are pooled, so this is a general price level.
- Chilli rests on about ten reporting markets and is noisy.
- **Sugarcane and sunflower have no model.** Mills buy sugarcane at a government-set price, and the dataset
  has under 3,000 records for it. Only 10 markets reported sunflower regularly, none
  of them in the second half of 2026. Both use the fixed baseline price in `astra_backend.py`.

### Refresh it

Forecasts age: the planner shows the date the prices run to. To update, move `END` in
`mandi_history.py` to a recent Wednesday, then:

    DATAGOV_API_KEY=... python mandi_history.py --fetch --build
    python price_model.py --train

A full download takes about half an hour; later ones fetch only the new weeks if the raw folder is kept.

## Yield model: illustrative only

The yield model is a Random Forest trained on **generated numbers**, not harvest records.
Its inputs are the gaps in soil N, P and K on one plot plus the weather. We found no
public Indian dataset that records those together with the yield that followed. Official
crop statistics give district averages with no soil readings, so training on them would
not make this model's answers real. The R2 printed during training only shows that the
model recovers our own formula.

The planner returns `yield_model_status: "illustrative"` and the app marks the gross
estimate "(illustrative yield)". Profit figures depend on this yield too. Replacing it
needs field trials that record soil N, P, K and harvested yield.
