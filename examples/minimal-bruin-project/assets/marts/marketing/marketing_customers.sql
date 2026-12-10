/* @bruin
name: marts.marketing_customers
type: duckdb.sql
owner: growth-team
description: Marketing customer dimension
materialization:
  type: table
depends:
  - stg.stg_users
columns:
  - name: user_id
    type: integer
    primary_key: true
    checks:
      - name: not_null
      - name: unique
  - name: email
    type: varchar
@bruin */

SELECT
  user_id,
  email
FROM stg.stg_users
