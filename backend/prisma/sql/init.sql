-- TimescaleDB extension (auto-enabled via Docker image)
CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;
-- UUID support
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- After Prisma migration runs, convert time-series tables to hypertables
-- Run AFTER initial Prisma migration:
-- SELECT create_hypertable('ball_trajectories', 'timestamp', if_not_exists => TRUE);
-- SELECT create_hypertable('player_tracking', 'timestamp', if_not_exists => TRUE);
-- SELECT create_hypertable('match_events', 'timestamp', if_not_exists => TRUE);
