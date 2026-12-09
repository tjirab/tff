""" @bruin
name: marts.scoring_churn
type: python
owner: ml-team
description: Customer churn scoring model
depends:
  - stg.stg_users
columns:
  - name: user_id
    type: integer
    primary_key: true
    checks:
      - name: not_null
      - name: unique
@bruin """


def materialize():
    return None
