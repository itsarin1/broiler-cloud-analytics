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

- V10: Representative body weight (g/bird)
- V11: Estimated daily feed disappearance (g/flock)
- V13: Average Daily Gain (g/bird/day)
- V14: Estimated Feed Conversion Ratio
- V15: Estimated Performance Index
- V21: Daily feed requirement (g/flock)
- V24: Feed target fulfillment (%)
- V25: Feed target difference (g)

## Reference Data

Cobb 500 Broiler Performance & Nutrition Supplement
and published broiler journal data.

## Validation

230 offline test checks passed.

## Limitations

- No live chicken experiment.
- Simulation and reference data only.
- Feed disappearance does not prove actual intake.
- Physical sensor validation remains necessary.
- Automatic cumulative feed currently assumes
  constant population.
- Weight and feed observation times must be aligned.
- Flock identity must be validated across histories.
- Not approved for live deployment.
- Simulation outputs must not be published
  as actual farm measurements.