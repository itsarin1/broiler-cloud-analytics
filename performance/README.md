# Si AIyam - Cloud Performance Analytics

Version: 1.0.0-offline

## Description

Cloud analytics module for broiler performance
monitoring in an Edge-Cloud IoT architecture.

## Functions

1. calculate_feed_requirement
2. calculate_feed_fulfillment
3. calculate_productivity
4. analyze_feed_history
5. analyze_weight_history
6. validate_daily_history
7. calculate_cumulative_feed
8. run_cloud_analytics

## Datastream Outputs

- V10: Mean of per-bird median weights from one validated sampling session (g/bird)
- V11: Estimated daily inventory disappearance (g/flock/day), never validated intake
- V13: Cumulative ADG, `(current mean g - initial mean g) / age_days` (g/bird/day)
- V14: Cumulative FCR, validated feed per bird / per-bird weight gain (dimensionless)
- V15: Performance Index, `survival % * mean weight kg * 100 / (age days * FCR)`
- V21: Cobb 500 age/sex daily reference feed x living population (g/flock/day)
- V24: Estimated daily disappearance / V21 x 100 (%)
- V25: V21 - estimated daily disappearance (g/flock/day)

## Reference Data

Daily feed targets come from the checked-in Cobb 500 Broiler Performance &
Nutrition Supplement 2022 table. Ages with missing daily-feed values remain
unavailable; values are not interpolated. The separate journal dataset is
external aggregate research, not a physical validation source for this
prototype.

## Validation

Run the offline regression tests in `test_performance_pipeline.py` together with
the repository-level cloud analytics tests. Test fixtures are simulations, not
farm observations.

## Limitations

- No live chicken experiment.
- Simulation and reference data only.
- Feed disappearance does not prove actual intake.
- Refill intervals require a confirmed refill amount; unknown gaps do not add
  disappearance and invalidate complete-period FCR.
- Physical sensor validation remains necessary.
- Automatic cumulative feed currently assumes
  constant population.
- Cumulative FCR and PI require validated history for every age-day through the
  configured age; a shorter feed period must not be used as full-cycle FCR.
- The standalone productivity formula helper assumes its cumulative-feed input
  has been validated; the integrated runner requires `VALID` cumulative history
  with `days_processed == age_days` before emitting FCR or PI.
- The integrated pipeline reports cumulative, age-to-date ADG, while Cloud
  Analytics V13 is interval ADG.
- Weight and feed observation times must be aligned.
- Flock identity must be validated across histories.
- Not approved for live deployment.
- Simulation outputs must not be published
  as actual farm measurements.