# How ASTRA ranks crops

Code: `crop_decision.py`. Tests: `test_crop_decision.py`. Stability check: `crop_weight_check.py`.

## Step 1: limits

A crop is not recommended when any of these is true. Price cannot override a limit.

| Check | Limit |
|---|---|
| Soil moisture | more than 15 points outside the crop's ideal band |
| Soil temperature | more than 8 °C outside the ideal band |
| Air temperature | more than 12 °C outside the ideal band |
| Salinity (EC) | below the crop's minimum, or at or above its limit |
| Soil pH (lab test only) | more than 0.5 outside the ideal band |
| Sowing season | more than 15 days outside the sowing months |
| Sensors | fewer than two of moisture, soil temperature and EC are usable |

The farmer can still choose the crop. The page lists every failed limit and asks for confirmation.

## Step 2: score out of 100

Each factor gives `fit x weight` points, and the points add up to the score.

| Factor | Weight | Fit is 1 when | Why this weight |
|---|---|---|---|
| Sowing season | 20 | in the sowing months (0.5 within 15 days of them) | A farmer cannot change the calendar. Largest single factor |
| Expected income | 18 | profit per hectare equals the best crop in the table | The reason to grow a crop, but it rests on price and yield estimates, so it stays below season |
| Salinity | 12 | EC is under half the crop's limit | Slow and costly to correct |
| Soil pH | 12 | inside the ideal band | Slow and costly to correct |
| Soil moisture | 10 | inside the ideal band | Irrigation or drainage can change it |
| Soil temperature | 10 | inside the ideal band | Cannot be controlled, but it overlaps with season |
| Water need | 10 | lowest crop coefficient in the table | Saving water is a goal of ASTRA |
| Soil nutrients | 8 | Soil Health Card rating "high" for N, P and K | Easiest to correct, with fertiliser. Counts more for crops that need more |

Soil factors together carry 52 points, so growing conditions outweigh income.

**These weights are engineering judgement.** The rule was: the harder a factor is to correct, and the
better it is measured, the more it counts. They were not fitted to yield records, and an agronomist
should review them. Published studies do not give weights that can be copied: they rely on soil
texture, depth, slope and rainfall, which ASTRA does not measure
([wheat, Gujarat](https://www.frontiersin.org/articles/10.3389/fagro.2025.1551494/full),
[rice and coconut, coastal India](https://pmc.ncbi.nlm.nih.gov/articles/PMC11906854/)).

**Does the exact weight matter?** `crop_weight_check.py` changes every weight at random by up to 25%,
200 times, over 108 field conditions. The first choice stayed the same in 90% of runs and stayed in the
top three in all of them.

## Rules that keep it honest

- A factor that was not measured is left out and its weight is shared among the others. The board has no
  pH or nutrient sensor, so both are left out unless the farmer enters a lab test.
- Impossible readings (-127 °C from an unplugged probe, EC 0) count as not measured.
- Fit is compared with fixed references, so one crop's score never changes because another was rejected.
- A mandi price more than 10 times above or below the usual price is ignored as a unit mistake.
- Every row shows its source: measured, lab test, live market price, crop calendar or estimate.
- Forecast heat and heavy rain are shown as a warning. They do not change the order, because the penalty
  is the same for every crop.

## Sources and limits

- N, P and K ratings: [ICAR-IISS](https://iiss.icar.gov.in/eMagazine/v4i1/12.pdf). Its table does not say
  whether P and K are elemental or oxide values.
- Salinity limits are ECe thresholds from the crop table. The probe reads bulk EC and is not calibrated
  against ECe, which is why fit starts to fall at half the limit.
- Sowing months are broad windows with extra months for states that raise a second crop. No complete
  official state-wise sowing table was found, so check them with the local Krishi Vigyan Kendra.
- Yield comes from a model trained on synthetic data. Without a live mandi price, price is an estimate too.

## Sunlight in the water plan

`sunlight.py` compares each BH1750 reading with the clear-sky light expected at that place and time, using
[about 120 lux per W/m²](https://ieee-dataport.org/open-access/conversion-guide-solar-irradiance-and-lux-illuminance).
The resulting sky clearness replaces the assumed sunshine in the FAO-56 equation.

- Night readings, readings older than 24 hours and 0 lux (sensor missing) are ignored.
- The sensor tops out near 54,600 lux, below full midday sun. A reading at the ceiling counts as clear sky.
- One reading moves the result only a little. A full day of readings decides most of it.
- The sensor must see the open sky. Shade from the enclosure or the crop looks like cloud.
