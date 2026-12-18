"""
살까말까 - '왜 한국에서만 평가가 낮을까?' 결과 정리

  python crawl/gap_report.py

app.py 가 화면에 쓰는 것과 같은 계산(load_games)으로 아래 숫자를 뽑아 보여 준다. 인터넷은 쓰지 않는다.
먼저 crawl/update_review_texts.py 와 crawl/review_topics.py 를 돌려 둬야 4~5번이 나온다.

  1. 한국어·영어 리뷰가 둘 다 충분한 게임에서, 한국 유저의 부정 비율이 영어권의 몇 배인지
  2. 한국어 부정 리뷰가 영어보다 보통 어떤 불만을 더(덜) 말하는지
  3. '한국 평가가 더 낮음' 게임과 다른 게임의 불만 종류가 다른지
  4. 가격, 앞서 해보기, 한국어 지원, 한국에서 얼마나 하는지에 따라 차이가 커지는지
  5. 게임마다 한국에서 특히 많은 불만
"""
import os
import statistics
import sys

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)
import app  # noqa: E402  (화면과 같은 기준으로 계산하려고 app.py 를 그대로 쓴다)


def neg(stats):
    return 100 - stats["rate"]


def table(title, groups):
    """groups: [(이름, [게임...])] → 묶음마다 게임 수, 평균 차이, '한국 평가가 더 낮음' 비율"""
    print(f"\n  {title}")
    for name, gs in groups:
        if not gs:
            continue
        low = sum(1 for g in gs if "ko_low" in g["_views"])
        print(f"    {name:<18} 게임 {len(gs):5,}개  평균 차이 {statistics.mean(g['gap'] for g in gs):4.1f}%p"
              f"  '한국 평가가 더 낮음' {low / len(gs) * 100:3.0f}%")


def quintiles(games, key, label):
    gs = sorted(games, key=key)
    n = len(gs)
    return [(label(gs[i * n // 5:(i + 1) * n // 5]), gs[i * n // 5:(i + 1) * n // 5]) for i in range(5)]


def main():
    games = app.load_games()
    both = [g for g in games if g["gap"] is not None]     # 한국어·영어 리뷰가 각각 MIN_SAMPLE 개 이상
    if not both:
        print("한국어와 영어 리뷰 수치가 둘 다 있는 게임이 없어요. 먼저 리뷰 수집을 해 주세요.")
        return

    # 1. 부정 비율 배수
    ratios = [neg(g["reviews"]["koreana"]) / max(0.5, neg(g["reviews"]["english"])) for g in both]
    harsher = sum(1 for g in both if g["gap"] > 0)
    print(f"1. 한국어·영어 리뷰가 각각 {app.MIN_SAMPLE}개 이상인 게임 {len(both):,}개")
    print(f"   한국 유저의 부정 리뷰 비율은 영어권의 {statistics.median(ratios):.2f}배 (중간값)")
    print(f"   한국 쪽 긍정률이 더 낮은 게임 {harsher / len(both) * 100:.0f}%,"
          f" {app.GAP_WARN}%p 이상 낮은 게임('한국 평가가 더 낮음') {sum(1 for g in both if 'ko_low' in g['_views']):,}개")

    comp = [g for g in games if g["_topics"] and g["_topics"]["en_sum"]]
    if not comp:
        print("\n2~5번은 crawl/review_topics.py 를 돌린 뒤에 나와요.")
        return

    # 2. 언어마다 늘 나는 차이
    print(f"\n2. 부정 리뷰 불만을 두 언어로 비교할 수 있는 게임 {len(comp):,}개의 평균 (한국어 비중 - 영어 비중)")
    for t, b in sorted(app.TOPIC_BASE.items(), key=lambda kv: -kv[1]):
        print(f"    {app.TOPIC_LABELS[t]:<8} {b * 100:+5.1f}%p")

    # 3. '한국 평가가 더 낮음' 게임과 다른 게임
    s = app.topic_summary(games)
    if s:
        print(f"\n3. '한국 평가가 더 낮음' 게임 {s['games']}개와 다른 게임 {s['others']}개의 (한국어 비중 - 영어 비중) 평균")
        for r in s["rows"]:
            print(f"    {r['label']:<8} 더 낮은 게임 {r['diff']:+5.1f}%p   다른 게임 {r['others_diff']:+5.1f}%p")
        print(f"   두 묶음의 차이가 가장 큰 불만: {s['top']['label']} {s['top']['gap']:+.1f}%p")
        print("   → 불만 종류는 거의 같다. 한국 유저가 다른 걸 싫어한다기보다 같은 문제를 더 엄하게 보는 쪽에 가깝다")

    # 4. 어떤 게임에서 차이가 큰가
    print("\n4. 어떤 게임에서 한국·영어권 차이가 큰가 (차이 = 영어 긍정률 - 한국어 긍정률)")
    priced = [g for g in both if g["initial_price"] > 0]
    table("가격대별 (5등분)", quintiles(priced, lambda g: g["initial_price"],
                                    lambda gs: f"{gs[0]['initial_price']:,}~{gs[-1]['initial_price']:,}원"))
    early = {g["appid"] for g in both if any(x["name"] == "앞서 해보기" for x in g["genres"])}
    table("앞서 해보기", [("앞서 해보기", [g for g in both if g["appid"] in early]),
                       ("정식 출시", [g for g in both if g["appid"] not in early])])
    table("한국어 지원", [("한국어 지원", [g for g in both if g["korean_support"]]),
                       ("한국어 미지원", [g for g in both if not g["korean_support"]])])
    share = lambda g: g["reviews"]["koreana"]["total"] / g["reviews"]["english"]["total"]
    table("한국어 리뷰가 영어 리뷰의 몇 %인지 (5등분, 적을수록 한국에서 덜 하는 게임)",
          quintiles(both, share, lambda gs: f"{share(gs[0]) * 100:.1f}~{share(gs[-1]) * 100:.1f}%"))

    # 5. 게임마다
    low = [g for g in comp if "ko_low" in g["_views"]]
    hot = [g for g in low if g["ko_topic"]]
    print(f"\n5. '한국 평가가 더 낮음' 게임 중 불만을 비교할 수 있는 {len(low)}개 가운데"
          f" 한국에서 특히 많은 불만이 있는 게임 {len(hot)}개")
    counts = {}
    for g in hot:
        counts[g["ko_topic"]["label"]] = counts.get(g["ko_topic"]["label"], 0) + 1
    print("   " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    print("   한국어 리뷰가 많은 게임부터:")
    for g in sorted(hot, key=lambda g: -g["reviews"]["koreana"]["total"])[:12]:
        t = g["ko_topic"]
        ex = g["_examples"].get(t["topic"], {}).get("text", "")
        print(f"    {g['name'][:24]:<24} 한국이 {g['gap']}%p 낮음 | {t['label']} 한국어 {t['ko']}% 영어 {t['en']}%"
              f" (보통 {t['base']:+d}%p) | {ex[:50]}")


if __name__ == "__main__":
    main()
