#!/usr/bin/env python3
"""Simple test script to verify database connectivity."""

from db import engine
from sqlalchemy import text

print("Testing database connection...")
print(f"Database URL: {engine.url}")

with engine.connect() as conn:
    result = conn.execute(text("SELECT version()"))
    version = result.scalar()
    print(f"✓ Connection successful!")
    print(f"PostgreSQL version: {version}")
    
    # Test table query
    result = conn.execute(text("SELECT COUNT(*) FROM videos"))
    count = result.scalar()
    print(f"✓ Videos table accessible: {count} videos in database")

print("\nDatabase connection is working correctly!")
