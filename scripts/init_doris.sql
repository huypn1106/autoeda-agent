-- Initialize Doris demo database and dedicated autoeda workload group.
CREATE DATABASE IF NOT EXISTS demo;

CREATE WORKLOAD GROUP IF NOT EXISTS autoeda
PROPERTIES (
    "cpu_share" = "10",
    "memory_limit" = "30%",
    "enable_memory_overcommit" = "true",
    "max_concurrency" = "8",
    "max_queue_size" = "20",
    "queue_timeout" = "5000"
);

SHOW WORKLOAD GROUPS;
