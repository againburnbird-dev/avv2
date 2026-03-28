import sqlite3

conn = sqlite3.connect('avito_data.db')
c = conn.cursor()

c.execute('SELECT COUNT(*) FROM listings')
total = c.fetchone()[0]

c.execute("SELECT COUNT(*) FROM listings WHERE is_broker=1")
brokers = c.fetchone()[0]

c.execute("SELECT COUNT(*) FROM listings WHERE seller_name IS NOT NULL AND seller_name != ''")
with_seller = c.fetchone()[0]

c.execute("SELECT COUNT(*) FROM listings WHERE revenue > 0 OR profit > 0")
with_fin = c.fetchone()[0]

print(f"Всего: {total}")
print(f"Брокеры: {brokers}")
print(f"С seller_name: {with_seller}")
print(f"С финансами (LLM): {with_fin}")
print(f"Без seller_name: {total - with_seller}")

print("\nТоп-10 продавцов:")
c.execute("SELECT seller_name, COUNT(*) as cnt FROM listings WHERE seller_name != '' GROUP BY seller_name ORDER BY cnt DESC LIMIT 10")
for r in c.fetchall():
    print(f"  {r[0]}: {r[1]}")

print("\nПримеры записей (последние 5):")
c.execute("SELECT url, title, price, seller_name, is_broker, revenue, profit FROM listings ORDER BY rowid DESC LIMIT 5")
for r in c.fetchall():
    print(f"  {r[1][:40]} | price={r[2]} | seller={r[3]} | broker={r[4]} | rev={r[5]} prof={r[6]}")

conn.close()
