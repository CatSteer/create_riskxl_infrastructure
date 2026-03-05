#!/usr/bin/env python3
"""
Create S2 count summary and folium choropleth HTML from Portfolio.parquet.
"""

import pyarrow.parquet as pq
import folium
from folium.plugins import MarkerCluster
import s2sphere
from collections import Counter
import json


def s2_cell_to_polygon(cell_id):
    """Convert S2 cell ID to polygon coordinates."""
    cell = s2sphere.Cell(s2sphere.CellId(cell_id))
    vertices = []
    for i in range(4):
        vertex = cell.get_vertex(i)
        latlng = s2sphere.LatLng.from_point(vertex)
        vertices.append([latlng.lat().degrees, latlng.lng().degrees])
    # Close the polygon
    vertices.append(vertices[0])
    return vertices


def main():
    print("Loading Portfolio.parquet...")
    table = pq.read_table('Portfolio.parquet')
    print(f"Total rows: {table.num_rows:,}")

    # Get S2 values and count by S2
    s2_values = table.column('S2').to_pylist()

    # Count by S2 cell (level 14)
    s2_counts = Counter(s2_values)
    print(f"Unique S2 level 14 cells: {len(s2_counts):,}")

    # Get center of NSW for map
    center_lat = -33.0
    center_lon = 149.5

    # Create folium map
    m = folium.Map(location=[center_lat, center_lon], zoom_start=6)

    # Find max count for color scaling
    max_count = max(s2_counts.values())
    min_count = min(s2_counts.values())

    print(f"Count range: {min_count} - {max_count}")

    # Add S2_14 cells as polygons with Reds colour scale
    print("Creating S2_14 cell polygons...")
    import math
    for s2_id, count in s2_counts.items():
        try:
            polygon = s2_cell_to_polygon(s2_id)

            # Color intensity based on count (log scale) - Reds colour scale
            intensity = math.log(count + 1) / math.log(max_count + 1)
            # Reds scale: white (255,255,255) to dark red (139,0,0)
            r = 255
            g = int(255 * (1 - intensity))
            b = int(255 * (1 - intensity))
            color = f'#{r:02x}{g:02x}{b:02x}'

            folium.Polygon(
                locations=polygon,
                color='darkred',
                weight=1,
                fill=True,
                fill_color=color,
                fill_opacity=0.7,
                tooltip=f'Count: {count:,}',
                popup=f'S2_14: {s2_id}<br>Count: {count:,}'
            ).add_to(m)
        except Exception as e:
            print(f"Error with cell {s2_id}: {e}")

    # Save to HTML
    output_file = 'portfolio_choropleth.html'
    m.save(output_file)
    print(f"\nSaved choropleth to {output_file}")

    # Also save S2 counts summary
    print("\nS2_14 Count Summary (top 20):")
    for s2_id, count in sorted(s2_counts.items(), key=lambda x: -x[1])[:20]:
        print(f"  {s2_id}: {count}")

    print("\nDone!")


if __name__ == '__main__':
    main()
