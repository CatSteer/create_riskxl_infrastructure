#!/usr/bin/env python3
"""
Create Portfolio.parquet by sampling from Industry_full.parquet.
For each SA3:
  - Get random x from beta distribution (range 0-0.5, mode ~0.05)
  - Sample x * (rows in SA3) from that SA3
Keep only GNAF_NUM and S2 columns.
"""

import pyarrow as pa
import pyarrow.parquet as pq
import numpy as np
import s2sphere
from collections import defaultdict

def beta_from_mode_and_range(mode, min_val, max_val):
    """
    Create beta distribution parameters for given mode and range.
    For mode=0.05 in range [0, 0.5], we need to scale.
    """
    # Scale mode to [0,1]
    scaled_mode = (mode - min_val) / (max_val - min_val)  # 0.05/0.5 = 0.1

    # For beta distribution, mode = (a-1)/(a+b-2) when a,b > 1
    # With mode=0.1, let's use a=2, b=10 gives mode=(2-1)/(2+10-2)=1/10=0.1
    # This gives a right-skewed distribution with most values near 0
    a, b = 2, 10
    return a, b, min_val, max_val


def main():
    print("Loading Industry_full.parquet...")
    table = pq.read_table('Industry_full.parquet')
    print(f"Total rows: {table.num_rows:,}")

    # Group indices by SA3
    sa3_codes = table.column('SA3_CODE').to_pylist()
    gnaf_nums = table.column('GNAF_NUM').to_pylist()
    s2_values = table.column('S2').to_pylist()

    sa3_to_indices = defaultdict(list)
    for i, sa3 in enumerate(sa3_codes):
        if sa3:  # Skip empty SA3
            sa3_to_indices[sa3].append(i)

    print(f"Found {len(sa3_to_indices)} unique SA3 codes")

    # Beta distribution parameters
    a, b, min_val, max_val = beta_from_mode_and_range(mode=0.05, min_val=0, max_val=0.5)

    np.random.seed(42)

    # Sample from each SA3
    sampled_gnaf_nums = []
    sampled_s2 = []

    for sa3, indices in sa3_to_indices.items():
        # Get random x from beta distribution, scaled to [0, 0.5]
        x = np.random.beta(a, b) * (max_val - min_val) + min_val

        # Number of samples from this SA3
        n_samples = int(x * len(indices))
        if n_samples < 1:
            n_samples = 1  # At least 1 sample per SA3

        # Sample indices
        sampled_idx = np.random.choice(indices, size=min(n_samples, len(indices)), replace=False)

        for idx in sampled_idx:
            sampled_gnaf_nums.append(gnaf_nums[idx])
            # Convert S2 level 19 to level 14
            s2_19 = s2_values[idx]
            s2_14 = s2sphere.CellId(s2_19).parent(14).id()
            sampled_s2.append(s2_14)

    print(f"Portfolio size: {len(sampled_gnaf_nums):,} rows")

    # Generate SI column (all 500000)
    n_rows = len(sampled_gnaf_nums)
    si_values = [500000] * n_rows

    # Generate AP column from beta distribution
    # Range: 2000-15000, mode: 5000
    # scaled_mode = (5000-2000)/(15000-2000) = 3000/13000 ≈ 0.231
    # Using a=3, b=8 gives mode ≈ 0.222 which scales to ~4886 (close to 5000)
    ap_min, ap_max = 2000, 15000
    ap_beta = np.random.beta(3, 8, size=n_rows)
    ap_values = (ap_beta * (ap_max - ap_min) + ap_min).astype(int)

    print(f"AP stats: min={ap_values.min()}, max={ap_values.max()}, mean={ap_values.mean():.0f}, median={np.median(ap_values):.0f}")

    # Create Portfolio.parquet
    portfolio_table = pa.table({
        'GNAF_NUM': pa.array(sampled_gnaf_nums, type=pa.uint32()),
        'S2': pa.array(sampled_s2, type=pa.uint64()),
        'SI': pa.array(si_values, type=pa.uint32()),
        'AP': pa.array(ap_values.tolist(), type=pa.uint32())
    })

    pq.write_table(portfolio_table, 'Portfolio.parquet', compression='snappy')
    print("Written Portfolio.parquet")

    # Show sample rate stats
    rates = []
    for sa3, indices in sa3_to_indices.items():
        x = np.random.beta(a, b) * (max_val - min_val) + min_val
        rates.append(x)

    print(f"\nSampling rate stats:")
    print(f"  Min: {min(rates):.3f}")
    print(f"  Max: {max(rates):.3f}")
    print(f"  Mean: {np.mean(rates):.3f}")
    print(f"  Median: {np.median(rates):.3f}")

    print("\nDone!")


if __name__ == '__main__':
    main()
