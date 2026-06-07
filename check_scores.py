from database.db import get_all_features

rows = get_all_features()
rows_with_feats = [r for r in rows if r.get('coffee_shops_count') or r.get('residential_buildings')]
print(f'Гексагонов с признаками: {len(rows_with_feats)} / {len(rows)}')

if rows_with_feats:
    sample = rows_with_feats[0]
    print(f"Пример: h3={sample['h3_index']}")
    print(f"  coffee={sample.get('coffee_shops_count')}")
    print(f"  res={sample.get('residential_buildings')}")
    print(f"  bus={sample.get('bus_stops_count')}")
    print(f"  score={sample.get('score')}")

# Top scores
top = sorted([r for r in rows if r.get('score') is not None], key=lambda x: x.get('score'), reverse=True)[:5]
print("\nТоп-5 гексагонов:")
for r in top:
    print(f"  score={r['score']:.1f}, res={r.get('residential_buildings')}, bus={r.get('bus_stops_count')}")
