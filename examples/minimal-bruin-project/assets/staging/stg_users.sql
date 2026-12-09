/* @bruin
name: stg.stg_users
type: duckdb.sql
owner: data-platform
description: Cleaned staging users
materialization:
  type: view
depends:
  - raw.users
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
FROM raw.users
