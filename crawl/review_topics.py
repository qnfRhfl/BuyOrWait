"""
살까말까 - 부정 리뷰의 불만 종류 나누기 ('왜 한국에서만 평가가 낮을까?')

  python crawl/review_topics.py        review_texts.db 의 리뷰를 나눠서 salkka.db 에 결과를 넣음 (1분 안팎, 인터넷 안 씀)
  python crawl/review_topics.py --peek 불만 종류마다 걸린 리뷰를 몇 개씩 보여 줌 (규칙이 잘 맞는지 눈으로 확인)

먼저 crawl/update_review_texts.py 로 리뷰를 받아 둬야 한다.

방법: 불만 종류마다 한국어·영어 낱말 규칙(정규식)을 두고, 리뷰 하나에 여러 종류가 걸릴 수 있다.
언어마다 불만이 나온 횟수 전체를 100으로 놓고 각 불만의 비율을 비교한다 (영어 리뷰가 평균 3배 길어서,
'리뷰 중 몇 %가 말했나'로 비교하면 영어 쪽이 모든 불만에서 높게 나온다).
그 게임의 두 언어 차이가 다른 게임들의 보통 차이보다 크게 벌어진 불만을 '한국에서 특히 많은 불만'으로 본다 (기준은 app.py).
규칙은 '버그는 없는데'처럼 부정하는 말과 '핵노잼'처럼 다른 뜻으로 쓰인 말을 일부 빼지만, 문맥을 다 알지는 못한다.
규칙을 고치면 crawl/test_review_topics.py 로 예전에 잘못 걸렸던 리뷰들이 여전히 맞게 나뉘는지 확인한다.
(이 결과를 처음 라벨로 삼아 KoELECTRA 같은 문장 분류 모델로 바꿀 수 있다)

salkka.db 에 쓰는 표
  review_topics          (appid, language, topic, hits, total, topical)  게임·언어마다 불만 종류별 리뷰 수
                         (total: 받은 부정 리뷰 수, topical: 그중 불만이 하나라도 걸린 리뷰 수)
  review_topic_examples  (appid, topic, excerpt, votes_up)      화면에 보여 줄 한국어 리뷰 한 줄 (욕설 없는 것)
  review_topic_labels    (topic, label, ord)                    불만 종류 이름
"""
import os
import re
import sqlite3
import sys
from datetime import datetime

import collect_games as cg

TEXT_DB = os.path.join(cg.PROJECT_DIR, "review_texts.db")

E = r"(?<![a-z])"          # 영어 낱말 앞
F = r"(?![a-z])"           # 영어 낱말 뒤

# 운영·소통에서 같이 쓰는 말: 개발사를 가리키는 말 + 그 개발사가 뭘 잘못했는지 말하는 말.
# '개발자'만 나왔다고 운영 불만으로 세면 '개발자 의도는 알겠는데' 같은 리뷰까지 걸려서, 둘이 가까이 있을 때만 센다
DEV_KO = r"(개발자|개발사|개발진|제작사|제작진|퍼블리셔|배급사|게임사(?=가|도|들|측|에서|의|놈|새끼)|운영진|운영사|운영팀)"   # '게임 사격'이 '게임사격'이 되므로 '게임사'는 조사가 붙을 때만
DEV_BAD_KO = (r"(버린|버림|버렸|버려|도망|손놓|손을놓|손뗌|손뗐|방치|무시|일안|일을안|일좀|안고치|못고치|안고침|무능|무책임|"
              r"돈만|돈에미|먹튀|관심없|관심이없|관심도없|답없|답이없|소통|대응|대처|잠수|포기|안일|무성의|게으|게을|태도|마인드|"
              r"약속|거짓말|구라|욕심|탐욕|양심|배짱|피드백|공지|뭐하|뭐함|정신차|반성|각성|역량|능력|이해도|멍청|등신|병신)")
DEV_EN = r"(devs?|developers?|publishers?|studio|company)"
# 이야기·엔딩이 나빴다고 말하는 말 ('스토리는 좋은데' 같은 칭찬은 빼려고)
BAD_KO = (r"(별로|구림|구려|빈약|부실|허접|엉망|최악|약하|약함|짧|노잼|재미없|지루|지겹|난해|개판|쓰레기|유치|진부|뻔하|뻔한|뻔함|"
          r"산으로|불친절|아쉽|실망|억지|엉성|부족|미완|용두사미|똥|병신|ㅄ|ㅈ같|좆같|어설|느리|느림|느려|단조|구멍|이해안|이해가안|없|허무)")
BAD_EN = (r"(bad|weak|boring|terrible|awful|poor|shallow|nonsensical|lazy|generic|clich[eé]d?|predictable|confusing|short|thin|"
          r"disappointing|uninspired|forgettable|dumb|stupid|cringe|cringey|mediocre|incoherent|rushed|meh|bland|non-?existent|"
          r"lackluster|lacklustre|garbage|trash|lacking|a mess)")
STORY_EN = r"(story|plot|writing|narrative|storyline|storytelling|ending)"
SMALL_KO = r"(작|적(?!당|절|어도)|짧|부족|빈약|아쉽|모자)"      # 분량이 적다 ('적당', '적어도'는 빼기)

# 불만 종류: (번호, 화면 이름, 한국어 규칙, 한국어 제외 규칙, 영어 규칙, 영어 제외 규칙)
# 한국어 규칙은 띄어쓰기를 모두 뺀 소문자 글에 맞춘다 ('재미 없' 과 '재미없' 을 같이 잡으려고).
# 그래서 '해서 버그' 가 '해서버그' 가 되어 '서버' 로 걸리는 일이 생기므로, 그런 경우를 하나씩 뺀다.
# 영어 낱말은 앞뒤가 다른 영어 글자가 아닐 때만 (예: 'ui' 가 'quit' 안에서 걸리지 않게)
TOPICS = [
    ("ops", "운영·소통",
     DEV_KO + r"[가-힣]{0,6}" + DEV_BAD_KO + "|"
     r"(안일한|무능한|무책임한|게으른|양심없는|돈에미친|멍청한|등신같은|병신같은|무성의한|찬밥대우하는|차별하는|무시하는)" + DEV_KO + "|"
     r"운영(진|팀|자|사|방식|정책|능력|상태|수준|마인드|태도)|게임운영|적대적운영|"
     r"운영(이|을|은|도)?(개판|엉망|최악|미숙|형편없|쓰레기|구림|구려|별로|병신|등신|답없|뭣같|못하|안하|안함|포기|문제)|"
     r"(유저|팬|커뮤니티)(와|랑|들과|과|들이랑)?소통|소통(을|도|이|은)?(안|없|부족|못하|하지않|단절|제로)|불통|"
     r"사후(지원|관리|처리|대처|대응)|유기했|"
     # '방치'는 '방치형 게임', '느긋하게 방치하면서', '사 놓고 방치' 처럼 플레이어 얘기가 많아서, 버그·핵을 내버려 둔다는 말일 때만
     r"(버그|오류|문제|찐빠|핵|이슈|채팅|해킹|비매너|트롤)(를|을|도|가|이|는|은|들|들을|들도|사용을|로)?[가-힣]{0,10}(?<!상대)방치|"
     r"(?<!상대)방치(된|되어|되는|되고|시킨|시켜|당)|(계속|그대로|아직까지|아직도|여전히|지금도|수년|몇년|몇달|몇개월|\d+(년|달|개월|주))[가-힣]{0,4}방치|(?<![아어여해쳐져워봐와되돼렸려])버린게임|버려진게임|버림받|로드맵|공약|"
     r"약속(을|한|했던|된|은|도)?(것|거|걸)?(도|을|를)?(안|못|어기|어겨|지키지|파기|위반)|"
     r"공지(도|가|를|하나)?(없|안|늦)|무공지|기습패치|무대응|대응(이|도|을|은)?(없|안|늦|느|미흡|최악|개판|엉망|형편없|이따|이딴|거지같|병신)|"
     r"(거지같은|최악의|느린|늦은|안일한|무성의한|미흡한|형편없는)(대응|대처)|고객센터|먹튀|기싸움|"
     r"업데이트(가|를|도)?(안|없|느|늦|끊)|(?<!한글)(?<!한국어)패치(가|를|도)?(안|없|느|늦|끊)|업뎃(이|을|도)?(안|없|느|늦|끊)",
     None,
     E + "(" + DEV_EN + r" (have |has |had |just |completely |simply |still |clearly |obviously |basically |essentially )?"
     r"(don'?t|doesn'?t|didn'?t|never|won'?t|refuse[sd]?|ignor\w*|abandon\w*|stopped|left|lied|gave up|killed|ruined|"
     r"cares? (only )?about|only care|have no|has no|are (lazy|greedy|incompetent|clueless|absent|silent|arrogant)|"
     r"is (lazy|greedy|incompetent|clueless|absent|silent|arrogant))|"
     r"(lazy|greedy|incompetent|clueless|absent|silent|arrogant|shady|scummy|braindead|brain-dead) " + DEV_EN + "|"
     r"(?<!i )(?<!i've )(?<!i had )(?<!are )(?<!being )(?<!were )(?<!or )abandon(ed|ing|ware)?(?! your)(?! my)(?! runs?)(?! the run)|"
     r"ignor(e|es|ed|ing) (the |their |all |any |player |community )?(community|players|feedback|complaints|reports|fans|playerbase|player base)|"
     r"(broken|empty|false|unfulfilled) promises?|promises? (that )?(never|were never)|promised (a |an |us |features?|updates?|content|to )|"
     r"(no|zero|poor|lack of|bad|terrible|non-?existent) communication(?! at all\. no (text|voice))(?! (or|and) (text|voice))|communication (is|was) (poor|bad|terrible|non-?existent|lacking|zero)|"
     r"roadmap|customer support|support team|no (more )?updates?|(stopped|stop|no longer) updating)" + F,
     None),
    ("bug", "버그·오류",
     r"버그|오류|에러|튕|팅기|팅김|팅겨|크래시|크래쉬|강종|강제종료|먹통|블랙스크린|검은화면|실행(이)?안|실행불가|켜지지|안켜|"
     r"진행불가|진행이안|세이브(가|파일)?(날|삭제|깨)|프리징",
     r"((팅기|튕기|튕김|크래시)(거나|나|고|랑|이나))?(버그|오류|에러|튕기?는?거?)(는|도|같은건|같은거는?|가)?(없|못봤|못느|발견못|별로없|딱히없|거의없)",
     E + r"(bugs?|buggy|glitch(es|y)?|crash(es|ed|ing)?|(?<!trial and )(?<!trial & )errors?|broken(?! promises?)(?! apart)(?! up)|"
     r"freez(e|es|ing)|froze|black screen|won'?t (launch|start)|doesn'?t (launch|start)|can'?t (launch|start)|soft ?lock(ed)?|"
     r"corrupt(ed|s)? (my |the |your )?(saves?|save files?|files?|data|progress)|(saves?|save files?|files?|data|progress) (got |is |was |gets |became )?corrupt(ed)?)" + F,
     E + r"(no|zero|without|never had any|not a single|barely any) (game )?(bugs?|crash(es)?|glitch(es)?)" + F),
    ("perf", "최적화·성능",
     r"최적화|(?<![디컬셀일알플])렉(?![시트션터])|(?<![블트크슬])랙|(?<!무적)프레임(?!싸움|단위|데이터|이득|손해)|프렘|\d+fps|fps(가|이)?(드랍|저하|떨어|낮|안나|박살)|끊김|끊겨|버벅|"
     r"스터터|발열|(?<!기)사양|(?<![a-z])(gpu|cpu|vram)(?![a-z])|그래픽카드|로딩(이|도|시간)?(길|느|오래)",
     r"최적화(는|가|도)?(좋|잘|괜찮|훌륭|굿)|렉(은|도)?없|프레임(은|도)?(잘|괜찮|좋)|(렉|랙|끊김|프레임드랍)[가-힣]{0,10}문제(는|도|가|은)?(없|전혀)",
     E + r"(optimi[sz](ation|ed)|performance|\d+ ?fps|fps (drops?|dips?|issues?|tanks?)|low fps|frame ?rate|frame drops?|stutter(s|ing)?|lag(gy|s)?|"
     r"runs? (like|poorly|terribl)|vram|gpu|cpu)" + F,
     E + r"((performance|optimi[sz]ation) (is|was) (fine|great|good|solid|excellent)|runs? (great|well|fine|smooth)|"
     r"(highly|well|very well|nicely|perfectly) optimi[sz]ed|no (issues|problems) with (the )?performance)" + F),
    ("server", "서버·매칭",
     # '해서 버그', '돌면서 버디' 처럼 '~서' 로 끝난 말과 '버…' 로 시작하는 말이 붙으면 '서버' 가 되므로 앞뒤 글자로 뺀다 (띄어쓰기를 빼서 생기는 일)
     r"(?<![쇼타캠매스맵리토키이펌점덤와로])핑(?!크|계|퐁|하나|찍|을찍)|(?<![면해어여워와져쳐러니되돼])서버(?![그전젼려린렸릴리티틴텨텼튼릇프디])|"
     r"접속(이|도|은|을|하면|할때|시)?(안|불가|오류|에러|문제|끊|실패|장애|지연|대기|못|튕|팅|렉)|"
     r"(?<!컨트롤러)(?<!패드)(?<!블루투스)연결(이)?(끊|안|불안)|매칭|매치메이킹|대기열|디스커넥|넷코드|네트워크|지역제한|지역락|"
     r"(동접|접속자|유저수|유저풀)(가|도|는|이)?(없|적|줄|0|망|박살|바닥)",
     None,
     E + r"(servers?|ping|(internet|online|server|network|stable|constant|unstable|lost|losing|poor|bad) connection|"
     r"connection (issues?|problems?|errors?|lost|drops?|failed|failures?|timed? ?out|to (the )?servers?)|"
     r"requires? (an |a constant |constant )?(internet|online) connection|"
     r"(keep|keeps|kept|got|get|getting|gets|being|randomly|constantly|always|frequent|constant|random) (getting )?disconnect(ed|s|ion|ions)?|"
     r"disconnect(s|ed|ion|ions)? (from (the )?(server|servers|game|host|lobby|match|session)|issues?|problems?|errors?|every|constantly|randomly|mid)|"
     r"matchmaking|queue(s|d)? (times?|for|forever|is|are|takes?|online)|(long|endless|infinite|matchmaking|ranked|solo|duo) queues?|in (the )?queue|latency|desync|netcode|region lock(ed)?|online only|dead game|no players|"
     r"empty (servers?|lobbies|lobby)|(nobody|no one|noone) (plays|playing|online)|player ?base (is )?(dead|gone|tiny|small|non-?existent))" + F,
     None),
    ("cheat", "핵·트롤",
     # '핵'은 '핵노잼·핵꿀잼·핵심·핵앤슬래시' 처럼 다른 뜻이 많아서, 핵을 쓰는 사람 얘기가 바로 이어질 때만 센다.
     # '컨트롤' 안의 '트롤' 은 빼기
     r"핵(?=쟁이|유저|사용|쓰|을|이(?!득)|이랑|이나|들|천지|천국|판|문제|방지|때문|만연|잡|안잡|못잡|신고|정지|밴|차단|투성|범벅|놈|"
     r"새끼|충|많|있|도|은|으로|임|인듯)|(월|에임|맵|스피드|속도|무적|오토|자동|치트)핵|"
     r"치터|치팅|에임봇|(?<![컨콘])트롤(?!부족|리)|비매너|어뷰징|팀킬|매크로(유저|충|쟁이|사용자|돌리|쓰는놈|천지|판)",
     r"핵(은|도|이|쟁이는|쟁이도)?(없|안보|못봤|거의없|별로없)",
     # 영어 'cheating' 은 'AI cheating'(컴퓨터가 반칙)이나 내가 치트를 쓴 얘기도 많아서, 다른 플레이어 얘기일 때만
     E + r"(cheaters?|hackers?|aimbots?|wall ?hacks?|(players?|people|someone|everyone|guys?|kids?|they) (are |is |keep |keeps |were |was )?(cheating|hacking)|"
     r"(rampant|blatant|constant|so much|full of|lots of|tons of) (cheating|hacking)|toxic|trolls|trolling|grief(er|ers|ing)|"
     r"smurf(s|ing)?|team ?kill(s|ing)?)" + F,
     None),
    ("balance", "밸런스",
     r"밸런스|밸패|너프|버프(좀|해줘|해주|필요|받은|먹은|안해)|하향(먹|당|패치|조정|시키|했|하더니)|상향(패치|조정|좀|해줘|해주)|"
     r"사기캐|성능차이|상성",
     r"밸런스(가|는|도)?[가-힣]{0,3}(좋|괜찮|잘맞|훌륭)",
     E + r"(?<!on )(balanc(e|ing)|nerf(s|ed|ing)?|buff(s|ed)?|overpowered)" + F,
     None),
    ("fun", "재미·콘텐츠",
     r"재미(가|는|도)?없|노잼|지루|지겹|반복|노가다|할게없|할것이?없|할거리(가|도)?(없|부족)|단조|"
     r"스토리[가-힣]{0,5}" + BAD_KO + r"|(유치한|빈약한|진부한|허접한|뻔한|짧은|수준의|엉망인|최악의|부실한|억지|어설픈|지루한|엉성한|산으로가는)스토리|개연성|"
     r"엔딩(이|은|도)?(허무|별로|최악|실망|엉망|구림|구려|개판|이상|노잼|억지|어이없)|(허무한|최악의|억지|어이없는)엔딩|"
     r"(콘텐츠|컨텐츠)(가|도|는|이)?[가-힣]{0,3}(부족|없|적(?!당|절|어도)|빈약|부실|모자|똑같|그대로|별로|재탕|우려먹|돌려막)|"
     r"(콘텐츠|컨텐츠)(양|량|볼륨)(이|도|은)?" + SMALL_KO + r"|볼륨(이|도|은)?" + SMALL_KO + r"|분량(이|도|은|가)?[가-힣]{0,8}" + SMALL_KO,
     None,
     E + r"(boring|repetitive|grind(y|ing)?|tedious|(no|lack of|not enough|little|barely any|zero) content|"
     r"content (is|was) (lacking|thin|missing)|shallow|not fun|unfun|dull|nothing to do|"
     r"(?!bad endings?)(" + BAD_EN[1:-1] + r"|no|lack of|barely any) " + STORY_EN + "|" +
     STORY_EN + r" (is|was|feels|felt) ((very|really|so|pretty|extremely|just|kinda|kind of|quite) )?" + BAD_EN + ")" + F,
     None),
    ("price", "가격·과금",
     # '가격'·'DLC' 는 '적당한 가격에 샀다', 'DLC까지 하고 싶었는데' 처럼 불만이 아닐 때도 많아서 비싸다는 말이 같이 있을 때만
     r"가격(이|은|도)?(좀|너무|진짜|넘)?(비싸|비쌈|높|사악|창렬|거품|미쳤|미친|과하|부담|양심)|가격(대비|에비해|에비하면|만큼|값)|가격뭐|가격장난|"
     r"비싸|비쌈|돈(이)?아깝|돈값|정가|과금|현질|가챠|뽑기|유료|시즌패스|확장팩|상술|"
     r"(?<![a-z])dlc(?![a-z])(가|는|도|를|을|로|만)?[가-힣]{0,4}(장사|팔이|팔아|팔고|가격|비싸|비쌈|강매|떡칠|상술|우려|쪼개|분할|유료|너무많)|"
     r"\d+만원|만원(이나|주고|짜리)|(?<![a-z])p2w(?![a-z])|페이투윈",
     r"가격(대비|에비해|에비하면)[가-힣]{0,6}(좋|괜찮|잘만|훌륭|혜자|만족|싸|저렴|할만|나쁘지않)|과금(게임|요소|유도)?(이|은|도|가)?(없|아니|아님)",
     r"(\$\d|" + E + r"(prices?|priced|overpriced|expensive|microtransactions?|mtx|pay ?to ?win|p2w|"
     r"paywall(ed)?|season pass|cash ?grab|money ?grab|greed(y)?|full price|not worth|"
     # 'DLC' 도 한국어처럼 비싸다·사야 한다는 말이 같이 있을 때만
     r"(overpriced|expensive|paid|day[- ]one|day 1|too many|so many|cut[- ]content) dlcs?|dlcs? (is|are|was|were) (overpriced|expensive|a cash grab|predatory|a scam)|"
     r"behind (a |the )?(paid )?dlcs?|dlc (cash grab|spam|hell|prices?|pricing)|(buy|purchase|pay for) (the |a |all the |more |every )?dlcs?|requires? (the |a )?(\S+ ){0,4}dlc|"
     r"(waste of|save your|wasted|lose your|lost my|spent|spend your|throw(ing)? (your |away )?|my|your) money(?!'s worth)(?!’s worth)|"
     r"money (hungry|back))" + F + ")",
     None),
    ("lang", "번역·한글",
     r"번역|오역|한글|한국어|자막|현지화|로컬라이|더빙|폰트|글씨|한패",
     r"(더빙|번역|한글화|현지화|자막)(은|는|만은|만큼은|도)?(정말|진짜|너무|아주)?(훌륭|좋|최고|굿|잘되|완벽)",
     # 영어 'translated into' 는 '실시간으로 바꿨다' 같은 다른 뜻도 많아서, 번역이 나쁘다는 말일 때만
     E + r"(translations?|mistranslat\w+|(poorly|badly|machine|google|auto|terribly|horribly|not|wrongly|mis)[- ]?translated|"
     r"translated (poorly|badly|terribly)|locali[sz](ation|ed)|subtitles?(?! roll)|dubbing|fonts?)" + F,
     None),
    ("control", "조작·편의",
     # '감도' 는 '호감도·타격감도' 처럼 다른 낱말 안에 많아서 '마우스 감도·감도 조절' 일 때만
     r"(?<!확률)(?<!주가)(?<!여론)(?<!결과)(?<!승부)조작|(?<![a-z])(컨|콘)트롤|키보드|게임패드|패드|키설정|키세팅|키바인딩|키매핑|키씹|마우스|"
     r"(마우스|조준|에임|카메라|패드|스틱|시점|회전|민)감도|감도(조절|설정|조정)|인터페이스|(?<![a-z])(ui|ux)(?![a-z])|"
     r"편의성|불편(?!충)|단축키|카메라",
     None,
     # 'control a country' 같은 동사는 빼고, 조작이 나쁘다는 말이거나 'controls'(조작법) 일 때만
     E + r"((?<!mind )(?<!mind-)(?<!quality )(?<!crowd )controls|control scheme|(bad|poor|terrible|awful|clunky|janky|unresponsive|wonky|weird|stiff|floaty|imprecise|lack of|no) control|"
     r"(camera|character|movement) controls?|control (is|was|feels|felt) (bad|terrible|awful|clunky|janky|unresponsive|stiff|floaty|imprecise|off)|"
     r"keyboard|controller|gamepad|key ?binds?|keybind(ing|ings|s)?|mouse|sensitivity|ui|interface|"
     r"(clunky|confusing|bad|terrible|awful|cluttered|janky|slow|annoying|endless|too many|nested|unintuitive|horrible) menus?|"
     r"menus? (is|are|was|were) (clunky|confusing|bad|terrible|awful|cluttered|janky|slow|annoying|unintuitive|horrible|a mess)|menu (navigation|system)|"
     r"clunky|(no|lack of|lacking|missing|basic|needs?|poor|zero) (qol|quality of life)|(qol|quality of life) (features?|improvements?|options?|changes?)|camera)" + F,
     None),
    ("account", "계정·안티치트",
     r"안티치트|안티칫|게임가드|nprotect|엔프로텍트|커널|(?<![a-z])psn(?![a-z])|플스계정|플레이스테이션|계정연동|연동강제|강제연동|연동필수|로그인|"
     r"(?<![이그저])(?<!그레네이드)(?<!로켓)(?<!유탄)(?<!미사일)(?<!수류탄)런처|ea앱|유비소프트커넥트|유비커넥트|로크스타런처|(?<![a-z])drm(?![a-z])|데누보|상시온라인",
     None,
     # 'log in' 은 '매주 접속했다' 같은 말도 많아서 못 하거나 억지로 해야 할 때만. 'grenade launcher' 같은 무기는 빼기
     E + r"(anti-?cheat|kernel|psn|playstation network|login|"
     r"(can'?t|cannot|couldn'?t|unable to|forced to|force you to|forces you to|have to|need to|must|required to|makes? you) log ?in|"
     r"log ?in (issues?|problems?|errors?|screen|required|bs|page|fails?|failed)|"
     r"(?<!grenade )(?<!rocket )(?<!missile )(?<!a )launchers?|ea app|ubisoft connect|rockstar launcher|drm|denuvo|"
     r"always[- ]online|(ubisoft|ea|epic|rockstar|social club|psn|playstation|microsoft|xbox|2k|bethesda|third[- ]party|3rd[- ]party|"
     r"separate|extra|another|external) accounts?|accounts? (link(ing|ed)?|required|requirement|creation|ban(ned)?|locked|suspended)|"
     r"link(ing)? (an |your |my )?accounts?|(create|make|connect|register) (an? |another |a new |your )?(\w+ )?accounts?|"
     r"requires? (an? )?(\w+ )?accounts?)" + F,
     None),
]
LABELS = {t[0]: t[1] for t in TOPICS}
_RULES = {
    "koreana": [(t[0], re.compile(t[2]), re.compile(t[3]) if t[3] else None) for t in TOPICS],
    "english": [(t[0], re.compile(t[4]), re.compile(t[5]) if t[5] else None) for t in TOPICS],
}
# 화면에 보여 줄 예문에서 뺄 말 (욕설, 혐오 표현)
CURSE = re.compile(r"시발|씨발|씨이?팔|ㅅㅂ|ㅆㅂ|병신|ㅂㅅ|좆|좃|ㅈ같|존나|ㅈㄴ|개새|새끼|새기|지랄|염병|니미|느금|애미|애비|씹|썅|"
                   r"닥쳐|뒤져|개줮|개줙|짱깨|쪽바리|짱개|련아|놈들|년들|ㅗ|"
                   r"김치맨|김치놈|조센|한남|한녀|홍어|틀딱|급식충|맘충|일베|메갈|워마드|흑형|똥남아|빨갱이|병1신|시1발")


def prepare(text, lang):
    """규칙을 맞출 글: 한국어는 띄어쓰기를 모두 빼고, 영어는 띄어쓰기를 하나로. 둘 다 소문자"""
    t = text.lower()
    return re.sub(r"\s+", "", t) if lang == "koreana" else re.sub(r"\s+", " ", t)


def topics_of(text, lang):
    """리뷰 하나에 걸린 불만 종류 집합"""
    s = prepare(text, lang)
    found = set()
    for topic, rule, skip in _RULES[lang]:
        if rule.search(s):
            # 부정하는 말('버그는 없는데')만 있고 다른 곳에서 다시 걸리지 않으면 뺀다
            if skip and not rule.search(skip.sub(" ", s)):
                continue
            found.add(topic)
    return found


def excerpt(text, topic, limit=90):
    """그 불만이 들어 있는 한 문장. 욕설이 있으면 None"""
    if CURSE.search(re.sub(r"\s+", "", text)):
        return None
    rule = dict((t, r) for t, r, _ in _RULES["koreana"])[topic]
    text = re.sub(r"\[/?[a-z0-9*=]+\]", " ", text)               # 스팀 리뷰 꾸밈 기호 [b] [h1] 빼기
    for sent in re.split(r"(?<=[.!?。])\s+|\n+", text):
        sent = sent.strip(" -*·•\t")
        if 12 <= len(sent) and rule.search(prepare(sent, "koreana")):
            return sent if len(sent) <= limit else sent[:limit - 1].rstrip() + "…"
    return None


def analyze(text_conn):
    """게임·언어마다 불만 종류별 리뷰 수와, 한국어 예문을 센다"""
    counts, totals, topical, examples = {}, {}, {}, {}
    for appid, lang, review, votes in text_conn.execute(
            "SELECT appid, language, review, votes_up FROM review_text "
            "ORDER BY appid, language, votes_up DESC, LENGTH(review) DESC"):
        key = (appid, lang)
        totals[key] = totals.get(key, 0) + 1
        found = topics_of(review, lang)
        if found:
            topical[key] = topical.get(key, 0) + 1
        for topic in found:
            counts[(appid, lang, topic)] = counts.get((appid, lang, topic), 0) + 1
            if lang == "koreana" and (appid, topic) not in examples:     # 도움이 됨 순이라 처음 나온 게 가장 도움이 된 리뷰
                ex = excerpt(review, topic)
                if ex:
                    examples[(appid, topic)] = (ex, votes)
    return counts, totals, topical, examples


def save(conn, counts, totals, topical, examples):
    conn.executescript("""
    DROP TABLE IF EXISTS review_topics;
    DROP TABLE IF EXISTS review_topic_examples;
    DROP TABLE IF EXISTS review_topic_labels;
    CREATE TABLE review_topics (appid INTEGER, language TEXT, topic TEXT, hits INTEGER, total INTEGER, topical INTEGER,
                                PRIMARY KEY (appid, language, topic));
    CREATE TABLE review_topic_examples (appid INTEGER, topic TEXT, excerpt TEXT, votes_up INTEGER,
                                        PRIMARY KEY (appid, topic));
    CREATE TABLE review_topic_labels (topic TEXT PRIMARY KEY, label TEXT, ord INTEGER);
    """)
    rows = []
    for (appid, lang), total in totals.items():
        for topic in LABELS:
            rows.append((appid, lang, topic, counts.get((appid, lang, topic), 0), total, topical.get((appid, lang), 0)))
    conn.executemany("INSERT INTO review_topics VALUES (?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO review_topic_examples VALUES (?,?,?,?)",
                     [(a, t, ex, v) for (a, t), (ex, v) in examples.items()])
    conn.executemany("INSERT INTO review_topic_labels VALUES (?,?,?)",
                     [(t, label, i) for i, (t, label, *_) in enumerate(TOPICS)])
    conn.execute("INSERT OR REPLACE INTO crawl_state (key, value) VALUES ('topics_at', ?)", (cg.now(),))
    conn.commit()


def peek(text_conn, per=6):
    """불만 종류마다 걸린 한국어·영어 리뷰를 몇 개씩 (규칙 확인용)"""
    for topic, label, *_ in TOPICS:
        print(f"\n== {label} ({topic})")
        for lang in ("koreana", "english"):
            shown = 0
            for (review,) in text_conn.execute(
                    "SELECT review FROM review_text WHERE language = ? ORDER BY RANDOM() LIMIT 400", (lang,)):
                if topic in topics_of(review, lang):
                    print(f"  [{lang[:2]}] {' '.join(review.split())[:110]}")
                    shown += 1
                    if shown >= per:
                        break


def main():
    if not os.path.exists(TEXT_DB):
        print("review_texts.db 가 없어요. 먼저 python crawl/update_review_texts.py 로 리뷰를 받아 주세요.")
        sys.exit(1)
    text_conn = sqlite3.connect(TEXT_DB)
    if "--peek" in sys.argv:
        peek(text_conn)
        return
    t0 = datetime.now()
    counts, totals, topical, examples = analyze(text_conn)
    text_conn.close()
    conn = cg.connect()
    conn.execute("CREATE TABLE IF NOT EXISTS crawl_state (key TEXT PRIMARY KEY, value TEXT)")
    save(conn, counts, totals, topical, examples)
    conn.close()
    n = sum(totals.values())
    print(f"리뷰 {n:,}개를 나눴어요 (게임 {len({a for a, _ in totals}):,}개, {(datetime.now() - t0).seconds}초).")
    for lang in ("koreana", "english"):
        tot = sum(v for (a, l), v in totals.items() if l == lang)
        if not tot:
            continue
        hits = {topic: sum(v for (a, l, t), v in counts.items() if l == lang and t == topic) for topic in LABELS}
        allhits = sum(hits.values()) or 1
        share = sorted(((h / allhits * 100, LABELS[t]) for t, h in hits.items()), reverse=True)
        top = sum(v for (a, l), v in topical.items() if l == lang)
        print(f"  {'한국어' if lang == 'koreana' else '영어'} 부정 리뷰 {tot:,}개 (불만이 걸린 리뷰 {top / tot * 100:.0f}%), 불만 중 비율: "
              + ", ".join(f"{label} {p:.0f}%" for p, label in share[:6]))
    print("app.py 를 켜 둔 상태면 브라우저만 새로고침하면 '자세히 보기'에 나와요.")


if __name__ == "__main__":
    main()
