"""
살까말까 - 가격 새로고침 스크립트

DB에 있는 모든 게임의 현재 원화 가격과 할인율을 다시 받아 price_history 에 새 줄로 쌓는다.
스팀이 가격만은 한 번에 여러 게임을 묶어서 주기 때문에(100개씩) 2만 개도 7~8분이면 끝난다.
리뷰·장르 같은 다른 정보는 건드리지 않는다.

할인은 수시로 바뀌니, 시연이나 발표 전에 한 번 실행하면 된다.
app.py 는 켜 둔 채로 실행해도 되고, 끝나면 화면을 새로고침하면 새 가격이 보인다.

실행:
  python crawl/update_prices.py   (PyCharm 에서는 파일을 열고 실행 버튼을 눌러도 된다)
"""
import time

import collect_games as cg

BATCH = 100      # 한 번에 물어보는 게임 수
SLEEP = 1.5      # 요청 사이 대기(초)


def fetch_batch(appids):
    """{appid: price_overview 또는 None} 을 돌려준다. 묶음 요청이 거절되면 반으로 나눠 다시 시도한다."""
    data = cg.get_json(cg.APPDETAILS, {
        "appids": ",".join(map(str, appids)), "cc": "kr", "filters": "price_overview",
    })
    time.sleep(SLEEP)
    if data is None:
        if len(appids) == 1:
            return {appids[0]: None}
        half = len(appids) // 2
        return {**fetch_batch(appids[:half]), **fetch_batch(appids[half:])}

    out = {}
    for appid in appids:
        item = data.get(str(appid)) or {}
        d = item.get("data")
        p = d.get("price_overview") if isinstance(d, dict) else None   # 가격이 없으면 data 가 [] 로 온다
        out[appid] = p if p and p.get("initial", 0) > 0 else None
    return out


def fetch_single(appid):
    """묶음 요청에서 가격이 안 나온 게임(패키지로만 파는 게임 등)을 하나씩 다시 확인한다."""
    data = cg.get_json(cg.APPDETAILS, {"appids": appid, "cc": "kr", "l": "korean"})
    time.sleep(SLEEP)
    item = (data or {}).get(str(appid)) or {}
    if not item.get("success"):
        return None, "스토어에서 내려감"
    d = item["data"]
    if d.get("is_free"):
        return None, "무료로 바뀜"
    price = cg.parse_price(d)
    return price, None if price else "가격 없음"


def main():
    conn = cg.connect()
    cg.init_db(conn)

    # 게임마다 마지막으로 저장된 가격 (무엇이 바뀌었는지 비교하려고)
    old = {r[0]: (r[1], r[2]) for r in conn.execute("""
        SELECT p.appid, p.final_price, p.discount FROM price_history p
        WHERE p.rowid = (SELECT rowid FROM price_history WHERE appid = p.appid
                         ORDER BY fetched_at DESC LIMIT 1)
    """)}
    appids = [r[0] for r in conn.execute("SELECT appid FROM games ORDER BY appid")]
    n_batches = (len(appids) + BATCH - 1) // BATCH
    print(f"게임 {len(appids):,}개의 가격을 다시 받아요. 약 {n_batches * (SLEEP + 0.6) / 60:.0f}분 걸려요.\n")

    stats = {"same": 0, "sale_start": 0, "sale_end": 0, "changed": 0}
    missing, examples = [], []

    def save(appid, initial, final, discount, source, t):
        conn.execute("""INSERT INTO price_history
                        (appid, initial_price, final_price, discount, price_source, fetched_at)
                        VALUES (?,?,?,?,?,?)""", (appid, initial, final, discount, source, t))
        before = old.get(appid)
        if before == (final, discount):
            stats["same"] += 1
            return
        kind = ("sale_start" if before and before[1] == 0 and discount > 0 else
                "sale_end" if before and before[1] > 0 and discount == 0 else "changed")
        stats[kind] += 1
        if before and len(examples) < 12 and kind != "changed":
            examples.append((appid, before, (final, discount)))

    try:
        for i in range(0, len(appids), BATCH):
            chunk = appids[i:i + BATCH]
            try:
                prices = fetch_batch(chunk)
            except RuntimeError as e:
                print(f"[{i // BATCH + 1}/{n_batches}] 실패: {e} (이 묶음은 건너뜀)")
                continue
            t = cg.now()
            for appid, p in prices.items():
                if p is None:
                    missing.append(appid)
                else:
                    # 스팀은 원화 가격을 100배 값으로 준다
                    save(appid, p["initial"] // 100, p["final"] // 100, p.get("discount_percent", 0), "app", t)
            conn.commit()
            print(f"[{i // BATCH + 1}/{n_batches}] {min(i + BATCH, len(appids)):,}/{len(appids):,}"
                  f" | 할인 시작 {stats['sale_start']:,} 할인 끝 {stats['sale_end']:,} 그대로 {stats['same']:,}")

        reasons = {}
        if missing:
            print(f"\n묶음으로 가격이 안 나온 게임 {len(missing):,}개를 하나씩 확인해요.")
        for n, appid in enumerate(missing, 1):
            try:
                price, why = fetch_single(appid)
            except RuntimeError:
                price, why = None, "요청 실패"
            if price:
                save(appid, *price, cg.now())
            else:
                reasons[why] = reasons.get(why, 0) + 1
            conn.commit()
            if n % 20 == 0 or n == len(missing):
                print(f"  {n}/{len(missing)}")
    except KeyboardInterrupt:
        conn.commit()
        print("\n중단했어요. 여기까지 받은 가격은 저장됐고, 다시 실행하면 처음부터 다시 받아요.")
        conn.close()
        return
    except cg.EndpointChanged as e:
        conn.commit()
        print(f"\n스팀 쪽 주소가 바뀌어서 멈췄어요: {e}\n이 메시지를 그대로 보여주면 코드를 고칠게요.")
        conn.close()
        return

    print("\n── 가격 새로고침 결과 ──")
    print(f"그대로 {stats['same']:,}개, 할인 시작 {stats['sale_start']:,}개, "
          f"할인 끝 {stats['sale_end']:,}개, 그 밖의 가격 변동 {stats['changed']:,}개")
    names = dict(conn.execute("SELECT appid, name FROM games"))
    for appid, (f0, d0), (f1, d1) in examples:
        print(f"  {names.get(appid, appid)[:30]}: {f0:,}원(-{d0}%) → {f1:,}원(-{d1}%)")
    for why, n in reasons.items():
        print(f"가격을 새로 받지 못한 게임 - {why}: {n:,}개 (예전 가격이 그대로 남아요)")
    on_sale = conn.execute("""
        SELECT COUNT(*) FROM price_history p WHERE discount > 0 AND p.rowid = (
            SELECT rowid FROM price_history WHERE appid = p.appid ORDER BY fetched_at DESC LIMIT 1)
    """).fetchone()[0]
    print(f"지금 할인 중인 게임: {on_sale:,}개")
    conn.close()


if __name__ == "__main__":
    main()
