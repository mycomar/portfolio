"""Is a headline good or bad news, for someone who owns shares?

Fixed rules on its words, in English and Turkish; nobody reads the article. Two kinds of signs are looked for:
  - something that moved: what it was (sales, costs, inflation...), and which way. Higher sales are good, higher costs are bad.
  - something that happened: a price target raised, a lawsuit, a trade truce.
Five levels: 2 good, 1 slightly good, 0 neutral, -1 slightly bad, -2 bad. How strong it is comes from what happened (a recall is worse than
a delay) and from how far something moved. With signs both ways the stronger side wins by one step; equal ones make it neutral. What
analysts think counts only when a headline has nothing else to tell. A question or a guess ("could", "expected") says nothing.

tell(title) and tell(title, is_it, name) give (level, why in a few words), or None when the words don't tell, which is shown as neutral. `is_it(text)` says whether a text names the company
the headline is listed under, `name` is its full name: what happens to another company in the same headline doesn't count.
"""
import re

from market import fold

# ---------------------------------------------------------------- what can move
# (how to say it went up, and down, up is good (1), bad (-1) or says nothing (0), words). The first that fits a place in the headline counts.
NOTHING = r"((stock|share|price|\w+) )?targets?( prices?)?|hedef fiyat\w*|(registered |authori[sz]ed )?capital( ceiling| requirements?| surcharges?)?|ceiling|surcharges?|sermaye\w*|tavan\w*|stakes?|positions?|holdings?|" \
          r"(crude |brent )?oil( prices?| futures?)?|gold( prices?)?|silver|copper|bitcoin|crypto|ether|sinir(lar)?i\w*|limit\w*|energy futures|natural gas|petrol fiyat\w*|altin(in|i)?|(gram|ons) altin\w*|gumus|dolar\w*|euro|" \
          r"imports?|ithalat\w*|dividend yields?|temettu verim\w*|net worth|fortune|bets?|funding|awareness|altcoin\w*"
ECONOMY = [
    ("", "", 0, NOTHING + r"|(home|house|housing) prices?|konut fiyat\w*"),
    ("more unemployment", "less unemployment", -1, r"unemployment( rate)?|jobless(ness| claims| rate)?|issizlik( oran\w*)?|issiz sayisi"),
    ("higher inflation", "lower inflation", -1, r"((core|annual|retail|consumer|headline) )*inflation( rate| gauge)?|\bcpi\b|\bppi\b|\bcore\b|(consumer|wholesale|producer|food|diesel|gasoline|gas|fuel|energy|petrol) prices|(yillik |cekirdek )*enflasyon\w*"),
    ("higher interest rates", "lower interest rates", -1, r"(interest |mortgage |lending |policy |key )*rates?\b|borrowing costs?|faiz\w*|(bond |treasury )*yields?|tahvil faiz\w*"),
    ("more debt", "less debt", -1, r"(public |national |budget |trade |current account )*(debt|deficit)|butce acig\w*|cari acik|dis ticaret acig\w*"),
    ("higher costs", "lower costs", -1, r"\bcosts?\b|maliyet\w*"),
    ("more worries", "fewer worries", -1, r"tensions?|fears?|worries|concerns?|uncertaint\w+|recession risks?|gerilim\w*|endise\w*|belirsizlik\w*"),
    ("higher tariffs", "lower tariffs", -1, r"tariffs?|gumruk vergi\w*"),
    ("higher exports", "lower exports", 1, r"exports?( growth)?|ihracat\w*"),
    ("more jobs", "fewer jobs", 1, r"payrolls?|job growth|jobs added|hiring|employment|istihdam\w*"),
    ("people spend more", "people spend less", 1, r"consumer spending|retail sales|household spending|perakende satis\w*"),
    ("more confidence", "less confidence", 1, r"(consumer |business |economic )?(confidence|sentiment)|guven endeks\w*"),
    ("higher production", "lower production", 1, r"industrial (production|output)|factory (output|orders)|manufacturing|sanayi uretim\w*"),
    ("faster growth", "slower growth", 1, r"(economic |gdp |global )*growth|\bgdp\b|econom(y|ies)|\bekonomi(si|miz)?\b|buyume\w*"),
    ("a stronger lira", "a weaker lira", 1, r"(turkish )?lira|\btl\b(?! )"),
    ("stocks rose", "stocks fell", 1, r"stocks?( market| exchange| futures?)?|shares?|equit(y|ies)|markets?|s&p( ?500)?|\bspx\b|nasdaq( futures?)?|dow jones|\bdow\b|\bftse\b|nikkei|kospi|bist ?\d*( endeks\w*)?|"
                  r"borsa\w*( istanbul\w*)?|hisse\w*|endeks\w*|piyasalar\w*|kapanis\w*|puan\w*|baraj\w*"),
]
COMPANY = [
    ("", "", 0, NOTHING + r"|s&p( ?500)?|nasdaq|dow jones|\bdow\b|bist ?\d*( endeks\w*)?|borsa\w*( istanbul\w*)?|endeks\w*|stock market( gains?| returns?)?|markets?|(?<!stock )(?<!share )prices?|fiyat\w*|"
              r"interest rates?|\brates?\b|inflation|enflasyon\w*|faiz\w*|yatirim\w*|lot\w*|islem\w*|notional|(yabanci|dolayli) pay\w*.*|pay (oran|sahip)\w*.*|pay\w*|temettu tarih\w*"),
    ("higher costs", "lower costs", -1, r"\b(costs?|expenses?|(capital|ai|capex) spending)\b|maliyet\w*|gider\w*"),
    ("more debt", "less debt", -1, r"\bdebts?\b|borc\w*"),
    ("a bigger loss", "a smaller loss", -1, r"(net )?loss(es)?|(net )?zarar\w*"),
    ("more worries", "fewer worries", -1, r"fears?|worries|concerns?|endise\w*"),
    ("more orders", "fewer orders", 1, r"orders?|backlog|bookings|siparis\w*"),
    ("more deliveries", "fewer deliveries", 1, r"deliveries|shipments|teslimat\w*"),
    ("more passengers", "fewer passengers", 1, r"passengers?( numbers| traffic)?|doluluk( oran\w*)?|yolcu( say\w*| trafi\w*)?"),
    ("a higher dividend", "a lower dividend", 1, r"dividends?( payout)?|temettu\w*|kar pay\w*"),
    ("a better outlook", "a weaker outlook", 1, r"((profit|earnings|revenue|sales|full-year|annual|q[1-4]|growth|\d{4}) )*(guidance|outlook|forecasts?|estimates?)|beklentisi(ni)?|ongoru\w*|tahmin\w*"),
    ("more cash coming in", "less cash coming in", 1, r"(free )?cash flow|nakit akis\w*"),
    ("higher profit", "lower profit", 1, r"(net |operating |quarterly )*(profits?|earnings|income|eps)( growth)?|(net |faaliyet )*\bkar(i|ini|lari|lilik|liligi)?\b|favok\w*"),
    ("better margins", "thinner margins", 1, r"((profit|gross|operating) )*margins?|marj\w*"),
    ("higher sales", "lower sales", 1, r"(revenues?|sales)( growth)?|ciro\w*|hasilat\w*|satis gelir\w*|satislari"),
    ("more demand", "less demand", 1, r"demand|taleb\w*|talep\w*"),
    ("higher production", "lower production", 1, r"production|output|uretim\w*"),
    ("a bigger market share", "a smaller market share", 1, r"market share|pazar pay\w*"),
    ("more users", "fewer users", 1, r"subscribers?|users|abone\w*"),
    ("a better rating", "a lower rating", 1, r"kurumsal yonetim not\w*|kredi not\w*|credit rating"),
    ("faster growth", "slower growth", 1, r"growth|buyume\w*"),
    ("shares rose", "shares fell", 1, r"stocks?( price)?|shares?|hisse\w*"),
]

# ---------------------------------------------------------------- which way
PLACE = r"(all-time|record|\w+-year|\w+-month|\w+-week|\d+ ?yilin|multi-year|yearly|new|fresh)"
MOVES = [      # (which way, takes what comes after it ("cuts its outlook", "rising costs"), words)
    (1, True, r"rais(e|es|ed|ing)|boost(s|ed|ing)?|lift(s|ed|ing)?|hik(e|es|ed|ing)|increas(e|es|ed|ing)|doubl(e|es|ed)|tripl(e|es|ed)|expand(s|ed)|gr[eo]w(s|n)?|rising|growing|soaring|surging|higher|record(?! date)|stok(e|es|ing)|improv(e|es|ed|ing)|accelerating"),
    (-1, True, r"cut(s|ting)?|lower(s|ed|ing)?|slash(es|ed|ing)?|trim(s|med|ming)?|reduc(e|es|ed|ing)|halv(e|es|ed)|suspend(s|ed)|scrap(s|ped)|falling|shrinking|declining|slowing|weak(er|ening)?|soft(er|ening)|shrinks|narrow(s|ed|ing)?|eas(e|es|ed|ing)|calm(s|ed|ing)?"),
    (1, False, r"(open|clos|end|finish|trad)\w* (\w+ )?(up|higher)|ris(e|es|en)|rose|jump(s|ed|ing)?|pop(s|ped)|surg(e|es|ed)|soar(s|ed)?|climb(s|ed|ing)?|gain(s|ed|ing)?|rall(y|ies|ied|ying)|advanc(e|es|ed|ing)|accelerat(e|es|ed)|rebound(s|ed|ing)?|"
               r"recover(s|ed|ing)?|strengthen(s|ed|ing)?|spik(e|es|ed|ing)|skyrocket(s|ed|ing)?|widen(s|ed|ing)?|mount(s|ed|ing)?|(edg|notch|tick|inch|mov|pick|creep|crept)\w* (up|higher)|(up|top(s|ped)) (about |nearly |almost |just |over |more than |by )?[$€]?\d[\d.,]*%?|"
               r"revised (up\w*|higher)|(above|beat(s|ing)?|exceed(s|ed|ing)?|top(s|ped|ping)?|overshoot(s|ing)?) (\w+ )?(estimates?|expectations?|forecasts?|consensus)|" + PLACE + r"[ -]highs?|"
               r"yuksel(di|iyor|is\w*|tti|tiyor|ten|tildi)|art(ti|iyor|is\w*|tirdi|irdi|iriyor|irildi)|firladi|sicradi|kanatlandi|ralli\w*|toparla(ndi|niyor)|hizlan(di|iyor)|buyu(du|yor)|rekor (kirdi|seviye\w*|tazeledi)|zirve(yi|sini) (gordu|yeniledi)|ivmelen(di|iyor)|(?<!to )hits? [$€]?\d[\d.,]*%?(?![-\w])"),
    (-1, False, r"(open|clos|end|finish|trad)\w* (\w+ )?(down|lower)|fall(s|en)?|fell|drop(s|ped|ping)?|declin(e|es|ed)|slid(e|es|ing)?|slip(s|ped|ping)?|slump(s|ed|ing)?|plung(e|es|ed|ing)|plummet(s|ed|ing)?|tumbl(e|es|ed|ing)|s[iau]nk(s|ing)?|retreat(s|ed|ing)?|"
                r"decreas(e|es|ed|ing)|shr[au]nk|shrink|contracted|crash(es|ed)|weaken(s|ed)?|cool(s|ed|ing)?|slow(s|ed)|dip(s|ped|ping)?|sell(s|ing)?[ -]?off|sold off|los(es|t|ing) (about |nearly |over )?\d[\d.,]*%|down (about |nearly |almost |just |over |more than |by |another )?\d[\d.,]*%?|"
                r"(edg|tick|inch|mov)\w* (down|lower)|revised (down\w*|lower)|(below|miss(es|ed|ing)?|short of|undershoot(s|ing)?) (\w+ )?(estimates?|expectations?|forecasts?|consensus)|" + PLACE + r"[ -]lows?|"
                r"dus(tu|uyor|us|usle|uste|usu|urdu|uruldu)|gerile(di|yor|me\w*)|azal(di|iyor|is\w*)|kaybetti|kayip\w*|cakildi|coktu|eri(di|yor)|zayifl(adi|iyor)|yavasl(adi|iyor)|daral(di|iyor)|altina (indi|dustu|geriledi)"),
]
TURKISH_MARKET = re.compile(r"\b(asti|asildi|ustune cikti)\b")          # a level of the index was passed; for a company these words mean anything
# How far: a percentage near it decides (more than this is a lot), else the word itself
A_LOT = {"stocks rose": 1.5, "stocks fell": 1.5, "shares rose": 5, "shares fell": 5}
FAR = re.compile(r"(soar|surg|plung|plummet|crash|skyrocket|tumbl|slump|rocket|sank|sinks?|collaps|firla|cakil|coktu|kanatlan|rekor|zirve|doubl|tripl|" + PLACE + r"[ -](high|low))")
LITTLE = re.compile(r"(edg|notch|tick|inch|slip|dip|eas)")
WEIGHTY = {"higher profit", "lower profit", "a better outlook", "a weaker outlook", "a higher dividend", "a lower dividend", "higher interest rates", "lower interest rates", "a better rating", "a lower rating", "higher tariffs"}
PERCENT = re.compile(r"(?:%\s?|yuzde )(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s?(?:%|percent)")
# Said of the company itself ("Nvidia jumps"), only these mean its shares
OF_SHARES = re.compile(r"(jump|pop|advanc|crash|surg|soar|climb|rall|slid|slip|tumbl|plung|plummet|s[iau]nk|fall|fell|ris|rose|gain|drop|dip|slump|rebound|sell|sold|los|up |down |edg|notch|tick|dus|yuksel|gerile|firla|sicra|kanat|cakil|deger|art|zirve|rekor)")

# ---------------------------------------------------------------- what can happen
# (2 good, 1 slightly good, -1 slightly bad, -2 bad; why; words). In a company's news it has to be named before it or close behind it
HAPPENS = [
    (2, "beat expectations", r"\b(beats?|topp?(s|ed)|exceed(s|ed)|smash(es|ed)|crush(es|ed)) ((?!its\b|their\b)\S+ ){0,5}(estimates?|expectations?|forecasts?|consensus)|\b(earnings|revenue|profit|sales) beat\b|beklenti\w* (asti|asan|uzerinde)"),
    (-2, "missed expectations", r"\bmiss(es|ed)? (\S+ ){0,5}(estimates?|expectations?|forecasts?|consensus)|\b(earnings|revenue|profit|sales) miss\b|\bfalls? short|disappoint(s|ed|ing)?\b|beklenti\w* altinda"),
    (1, "price target raised", r"(\brais\w+|\blift\w*|\bboost\w*|\bhik\w+|\bincreas\w+|\bup(s|ped)) (\S*[^\s,] ){0,6}targets?|targets? (?!has |have )(\S+ )?(raised|lifted|hiked|boosted|increased|upped)|hedef fiyat\w* (\S*[^\s,] ){0,6}(yukseltti|yukseltildi|artirdi|artirildi)"),
    (-1, "price target cut", r"(\bcut\w*|\blower\w*|\btrim\w*|\bslash\w*|\breduc\w+) (\S*[^\s,] ){0,6}targets?|targets? (\S+ )?(cut|lowered|trimmed|slashed|reduced)|hedef fiyat\w* (\S*[^\s,] ){0,6}(dusurdu|dusuruldu|indirdi)"),
    (1, "upgraded", r"\bupgraded\b|\brating upgrade|\bupgrade to\b|\bgets (\S+ ){0,4}upgrade\b|\bupgrades (\S+ ){1,5}(stock|shares|to )|\bnot(u|unu|larini) (\S+ ){0,3}(yukseltti|artirdi|yukseltildi)|(focus|conviction) list|\byukari yonlu revize"),
    (-1, "downgraded", r"\bdowngrad(e|es|ed|ing)\b|\bnot(u|unu|larini) (\S+ ){0,3}(dusurdu|indirdi|dusuruldu)|\basagi yonlu revize"),
    (2, "won a deal", r"\b(win|wins|won|lands?|landed|secures?|secured|bags|awarded) (\S+ ){0,6}(contract|order|deal|tender|approval|rights)s?\b|\b(receives?|received|gets?|got) (\S+ ){0,3}(orders?|approval)\b|ihale\w* (\S+ ){0,2}(kazandi|aldi)|siparis\w* aldi|yeni siparis\w* al"),
    (1, "relief from a court or regulator", r"\b(legal|court) (relief|victory|win)|\breprieve\b|\bwins? (\S+ ){0,3}(appeal|lawsuit|court|case)\b|lawsuit (\S+ )?(dismissed|dropped|tossed)|davayi kazandi|beraat"),
    (-2, "trouble with a court or regulator", r"\bsued\b|\blawsuits?\b|\bprobes?\b|\binvestigat(es|ed|ion|ions|ing)\b|\bfined\b|\bfac(es|ing) (\S+ ){0,5}(penalty|fines?|probe|lawsuits?|charges|ban|trial)\b|"
         r"\bantitrust\b|\bsubpoena|\bcharged with|\bordered to\b|\bforced to\b|\bdava ac(ti|ildi)|\bceza(si)? (kesti|kesildi|verdi|aldi)|para cezasi|\bsorusturma\b(?! (yok|sona|bitti|kapan))"),
    (-1, "a regulator or court looks into it", r"\bunder scrutiny|\bfac(es|ing) (\S+ ){0,5}(scrutiny|blow)\b|\btakes? aim at|\balleg(e|es|ed)\b|\bunexpected blow"),
    (-2, "a cyberattack", r"cyber ?attack|\bhack(ed|ers)\b|data breach|siber saldiri"),
    (-2, "a recall", r"\brecall(s|ed|ing)\b|geri cagir"),
    (-2, "a strike or a breakdown", r"\boutages?\b|\bexplosion|\bon strike\b|\bstrike action|\bwalkout|\bgreve? (gitti|basladi|karari)|\byangin\b|\bpatlama\b"),
    (-1, "a delay", r"\b(delays?|delayed|postpones?|postponed) (\S+ ){0,3}(10-?[qk]|report|results|launch|production|filing|deliver\w+|plant|project)|ertele(di|ndi)"),
    (-1, "job cuts", r"\blayoffs?\b|\blays? off\b|\bjob cuts?\b|\bcut(s|ting)? (\S+ ){0,4}(jobs|workforce|staff)\b|isten cikar"),
    (-2, "it may run out of money", r"bankrupt|chapter 11|\bdefaults? on|\bdefaulted|konkordato|\biflas|\btemerru[td]"),
    (-2, "a warning", r"profit warning|\bwarns? (of|on|about|that) (\S+ ){0,5}(sales|profits?|revenue|earnings|demand|weak\w*|slow\w*|loss\w*)|\bkar uyarisi"),
    (-2, "a warning", r"\b(warn(s|ed)? of|expects?|sees|faces?|braces for|flags) (\S+ ){1,5}hit\b"),
    (2, "strong results", r"\b(strong|positive) (\w+ )?(quarter|results|earnings|sales|trial|data)\b"),
    (-2, "weak results", r"\b(weak|soft|poor|dismal|disastrous) (\w+ )?(quarter|results|earnings|sales)\b|\bearnings (disaster|shock|flop)"),
    (-2, "a loss", r"\b(posts?|posted|reports?|reported|swings? to|swung to) (\S+ ){0,3}(net |quarterly )?loss\b|\b(cash flow|earnings|profit) (\S+ )?(was|is|turn(s|ed)) negative|zarar(i|ini)? acikla|\bzarar etti|zarara gecti|\bnet zarar(i)? (surdu|artti|buyudu)"),
    (2, "back to a profit", r"\breturn(s|ed)? to (a )?profit|\bsw[iu]ngs? to (a )?profit|\bkara gecti"),
    (2, "a record", r"\brecord (\w+ )?(quarter|year|results|revenues?|sales|profits?|earnings|deliveries|orders|backlog)\b|\brekor (ciro|kar|satis|siparis|ihracat|uretim)\b"),
    (1, "higher sales", r"\d% (\w+ )?(revenue|sales) (growth|increase|jump|gain)\b"),
    (1, "higher profit", r"\d% (\w+ )?(profit|earnings) (growth|increase|jump|gain)\b"),
    (-1, "a problem", r"\bfac(es|ing) (\S+ ){0,5}(problems?|risks?|challenges?|headwinds|backlash|pressure|crisis)\b|\b(growing|big|serious|new) (problem|risk|threat)\b|\b(warning|bad news) for\b|\btroubling\b|\bdeteriorat\w+|\bgone wrong\b|\bbacklash\b"),
    (1, "a long run of gains", r"\b(straight|consecutive) (annual |weekly |monthly |daily )?(gain|rise|advance)s?\b"),
    (-1, "a long run of losses", r"\b(straight|consecutive) (annual |weekly |monthly |daily )?(loss|losse|decline|drop|fall)s?\b"),
]
OF_COMPANY = [
    (1, "a new deal", r"^(?!.*satin al).*(\b(dev|yeni) anlasma\b|\b(sozlesme|anlasma)\w* imzalad)"),
    (1, "a dividend payment", r"\btemettu\w* (\S+ ){0,5}(dagit(acak|iyor|ti|ilacak)|odeyecek|odedi|yapti|yapacak|gerceklest\w+)|\bannounces (\w+ )?(quarterly |special |cash )+dividend"),
    (2, "shares rose", r"\btavan (oldu|yapti)"),
    (-2, "shares fell", r"\b(lost|loses|losing) (\S+ ){0,3}(half|third|quarter|\d+%) (of )?its (market )?value|\btaban (oldu|yapti)"),
    (1, "shares rose", r"\bpozitif (hava|katki|ayris)|\bprimli\b|\bhighest (\w+ )?(close|level|price)\b|%\s?\d\S* (yakin |varan )?(prim\b|yukselis|deger kazan)"),
    (-1, "shares fell", r"\blowest (\w+ )?(close|level|price)\b|\b(biggest|worst) (\S+ )?(loser|performer)\b|%\s?\d\S* (yakin |varan )?(kayip|dusus|deger kayb)"),
    (1, "did better than the market", r"\boutperformance\b|\boutperform(s|ed)\b|\boutpac(es|ed)\b|\b(exceeds|surpasses|beats|laps|tops) (the )?(stock )?market"),
    (-1, "did worse than the market", r"\bunderperform(s|ed)\b|\blag(s|ged) (\S+ )?(market|s&p)"),
    (-1, "having a hard time", r"\bstumbl(e|es|ed)\b|\bstruggl(es|ed|ing)\b|\bunder pressure\b"),
]
OPINION = [      # what somebody thinks of its shares
    (1, "analysts are positive", r"\bsees? (\S+ ){0,3}upside|\btop picks?\b|\b(outperform|overweight|buy) rating|\bal' tavsiye|\bal tavsiye|\balim onerisi|\bgetiri potansiyeli|\bturn(s|ed|ing)? bullish\b"),
    (-1, "analysts are negative", r"\bdownside\b|\b(underperform|underweight|sell|reduce) rating|\b(rating|cut) to sell\b|\bsat' tavsiye|\bsat tavsiye|\bturn(s|ed|ing)? bearish\b"),
]
OF_ECONOMY = [
    (1, "stocks rose", r"\bpozitif acil|\byukselisle (acil|basla|tamamla|kapa)|\bibre yukari|\bbull market\b"),
    (-1, "stocks fell", r"\bnegatif acil|\bdususle (acil|basla|tamamla|kapa)|\bsatis baskisi|\bdeste(k|gi) kirildi|\bbear market\b"),
    (2, "a trade deal", r"\b(agree|agrees|agreed|extend|extends|extended|sign|signs|signed|reach|reaches|reached|strike|strikes|struck|clinch\w*|extension) (\S+ ){0,4}(trade|tariff) (truce|deal|agreement|pact)|trade (truce|deal) (extension|extended|reached|signed)"),
    (-2, "a trade dispute", r"\b(slaps?|slapped|impos(es|ed)|threatens?|unveils?|announces?) (\S+ ){0,5}tariffs?\b|\btrade war\b|\btrade (talks|deal|truce) (collapse|break|stall|end)\w*|yeni gumruk vergi"),
    (2, "lower interest rates", r"\b(cuts?|lowers?|lowered|slash\w*) (\S+ ){0,3}rates?\b|\brate cuts?\b|faiz\w* (\S+ ){0,3}(indirdi|dusurdu)|faiz indirimi"),
    (-2, "higher interest rates", r"\b(raises?|raised|hikes?|hiked|lifts?|lifted) (\S+ ){0,3}rates?\b|\brate (hike|rise|increase)s?\b|faiz\w* (\S+ ){0,3}(yukseltti|artirdi)|faiz artirimi|faiz artisi"),
    (-1, "a weak economy", r"\bweakness\b|\bstagnation\b|\beconom\w+ (\S+ ){0,4}disappoint|\bfalls? into recession|resesyona girdi"),
]

GUESS = re.compile(r"\b(could|may|might|would|should|can|if|expect(s|ed|ing)?|predict(s|ed|ion)?|project(s|ed)|likely|poised|set|about to|headed|hopes?|odds|chances?|bets?|wants?|possible|potential\w*|sees|eyes|ahead of|before|until|test|"
                   r"will|why .* could|not|no|never|without|fail(s|ed)? to|\w+n't|cannot|consider\w*|avoids?|prevents?|next|ready|prepares?|fear of|calls? for|urges?)\b")
GUESS_AFTER = re.compile(r"\b(beklen\w+|bekliyor|beklentisi|olabilir|potansiyel\w*|ihtimal\w*|tahmin\w*|\w+(abilir|ebilir)|mi|mu|(yukselisi|dususu|kaybi|artisi)?\W*(sinirla|durdu|frenle|engelle)\w*)\b")
NOT_SURE = re.compile(r"^.{0,8}\b(expected|likely|in doubt|could|may|might|would|potential)\b")
FROM = re.compile(r"\b(from|below|off|near|under) (its |a |an |their |the )?$")
THEORY = re.compile(r"\b(explained|preview|what to (know|expect)|outlook 20\d\d|20\d\d outlook|dot plot|week ahead|scenario\w*|guide)\b")
SPLIT = re.compile(r"(?<=[a-z0-9%)’'\"][.!?…])\s+(?=[\W]*[A-ZÇĞİÖŞÜ0-9])|(?<=[!?])\s+|\s*[;|]\s*|:\s+|\s+[-–—]\s*|(?<=\w)—(?=\w)")
SHORTENED = re.compile(r"\b(Inc|Corp|Co|Ltd|Dr|Mr|Mrs|Ms|St|vs|No|U\.S|Sept|Dec|Nov|Oct|Aug|Jan|Feb|Mar|Apr|Jun|Jul)\.", re.I)
CLAUSE = re.compile(r",(?=\s)|\b(?:but|as|while|after|amid|despite|though|although|following|because|when|ama|ancak)\b")
BETWEEN = re.compile(r"\W*((%?\d[\d.,]*(?![\d.,])%?|yuzde|neden|bugun|gune|gunu|yeniden|sert|hizla|yine|is|are|was|has|have|just|still|also|now|again|already|reportedly|even|stock|shares?|investors|premarket|today)\W*)*")
THEN = re.compile(r",|\W*($|[$€]?\d|(on|as|after|amid|by|to|in|over|from|again|further|today|sharply|nearly|almost|about|more|most|ahead|following|despite|and|but|for|with|premarket|early|before|since|this|while|when|overnight|slightly|past|against|at|vs)\b)")
APART = re.compile(r"\b(and|or|on|by|to|with|at|from|for)\b")
STILL_IT = re.compile(r"\W*(the (stock|shares|company)|its?|shares|stock|revenue|sales|profits?)\b")
CARRIES_ON = re.compile(r"\W*((an?|its?|\d[\d.,]*(?![\d.,])%?|\w+-(day|week|month|year)|(two|three|four|five|six|\d+) (days?|weeks?|months?|years?)|and|then|still|also|now|it|they|have|has|is|are|was|just|later|anyway|even|again|well)\W*)*")
TICKERS = re.compile(r"\s*\((?:[A-Za-z]+\s?:\s?)?[A-Z][A-Z0-9.\-]{0,6}(?::[A-Z]+)?\)")
AGAINST = re.compile(r"\b(despite|although|in spite of)\b.*")
ASIDE = re.compile(r"\beven (as|though)\b")
SOMEBODY_ELSE = re.compile(r"[\s-]*(backed|rival|supplier|partner|competitor|customer|investor|exit)\b")


def compiled(rows):
    return [((up, down), good, re.compile(r"(?<![\w&])(?:%s)(?!\w)" % words)) for up, down, good, words in rows]


ECONOMY, COMPANY = compiled(ECONOMY), compiled(COMPANY)
MOVES = [(way, takes, re.compile(r"\b(?:%s)(?!\w)" % words)) for way, takes, words in MOVES]
HAPPENS, OF_COMPANY, OF_ECONOMY, OPINION = ([(m, why, re.compile(words)) for m, why, words in rows] for rows in (HAPPENS, OF_COMPANY, OF_ECONOMY, OPINION))
TARGETS = re.compile(r"price target (?:\S+ ){0,4}?to [^\d ]{0,3}([\d.,]+) from [^\d ]{0,3}([\d.,]+)")


def things(text, rows):
    """[(start, end, how to say it, good)] of everything in the text that can move; where two fit the same place, the first in the list."""
    found = []
    for say, good, words in rows:
        for m in words.finditer(text):
            if not any(m.start() < e and s < m.end() for s, e, *_ in found):
                found.append((m.start(), m.end(), say, good))
    return sorted(found)


def how_much(clause, start, stop, why):
    """2 when it moved a lot, 1 when a little."""
    near = [float((m.group(1) or m.group(2)).replace(",", ".")) for m in PERCENT.finditer(clause) if m.start() < stop + 22 and m.end() > start - 22]
    if near:
        return 2 if near[0] >= A_LOT.get(why, 10) else 1
    word = clause[start:stop]
    return 1 if LITTLE.match(word) else 2 if FAR.search(word) or why in WEIGHTY or clause[:start].rstrip().endswith(("sert", "buyuk", "sharp")) else 1


def moved(clause, rows, us, last, turkish):
    """What moved in this piece of the headline: [(2, 1, -1 or -2, why)], and the last thing it spoke of.
    `us`: where the company is named in it, as (start, end)."""
    out, named = [], things(clause, rows)
    ways = sorted((m.start(), m.end(), way, takes) for way, takes, words in MOVES for m in words.finditer(clause))
    if us is None and turkish:
        ways += [(m.start(), m.end(), 1, False) for m in TURKISH_MARKET.finditer(clause)]
    end = 0
    for start, stop, way, takes in ways:
        if start < end:                        # inside the one before: "edges up"
            continue
        end = stop
        if any(x[0] <= start < x[1] for x in named if not x[3]):      # part of something that says nothing
            continue
        if FROM.search(clause[:start]) or us and us[0] > start and not turkish:
            continue
        if GUESS.search(clause[:start]) or (GUESS_AFTER if turkish else NOT_SURE).search(clause[stop:]):
            continue
        before = [x for x in named if x[1] <= start and start - x[1] <= 45]
        after = [x for x in named if x[0] >= stop and x[0] - stop <= 28 and not APART.search(clause[stop:x[0]])]
        what = after[0] if after and (takes or clause[stop:].startswith(" in ")) else before[-1] if before else None
        itself = us and us[1] <= start and OF_SHARES.match(clause[start:stop]) and BETWEEN.fullmatch(clause[us[1]:start]) and (turkish or THEN.match(clause[stop:]))
        if what and what[2][0] == "higher profit" and re.match("sell|sold|rall|plung", clause[start:stop]):      # "after its earnings sell-off"
            continue
        if itself:
            why = "shares rose" if way > 0 else "shares fell"
            out.append((way * how_much(clause, start, stop, why), why))
        elif what is None and last and CARRIES_ON.fullmatch(clause[:start]):
            what = last
        if not itself and what and what[3]:
            why = what[2][way < 0]
            out.append((way * what[3] * how_much(clause, start, stop, why), why))
    return out, named[-1] if named else last


# These may name the company behind them: "downgrades Apple", "a probe into Tesla". With the others whoever did it comes first
BEHIND = ("price target raised", "price target cut", "upgraded", "downgraded", "trouble with a court or regulator", "a regulator or court looks into it", "a problem", "analysts are positive", "analysts are negative")


def named_in(part, is_it, name=""):
    """Where the company is named in this piece: the shortest run of words that names it, the earliest of them, with the rest of its
    name when that follows. (start, end) or None"""
    own = [w for w in re.findall(r"[a-z0-9&]+", fold(name)) if len(w) > 2]
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", part)]
    for n in range(1, 5):
        for k in range(len(words) - n + 1):
            if is_it(part[words[k][0]:words[k + n - 1][1]] + " a"):       # a ticker alone would look like a headline in capitals
                last = k + n - 1
                while last + 1 < len(words) and any(fold(part[slice(*words[last + 1])]).startswith(w[:6]) for w in own):
                    last += 1
                return words[k][0], words[last][1]
    return None


def pieces(text):
    """The sentences and parts of a headline, each with what it ends with."""
    at = 0
    for m in list(SPLIT.finditer(text)) + [None]:
        part = text[at:m.start() if m else None]
        if part.strip():
            yield part, (m.group().strip() if m else "")
        at = m.end() if m else at


def tell(title, is_it=None, name=""):
    text = SHORTENED.sub(lambda m: m.group().replace(".", ""), TICKERS.sub("", title).replace("’", "'"))
    turkish = bool(re.search(r"[çğışöüÇĞİŞÖÜ]", title))
    if not is_it and THEORY.search(fold(text)):
        return None
    # `topic`: it starts with the name and a colon, so all of it is about the company. `ours`: the last one spoken of was the company
    signs, last, topic, ours, main_point = [], None, False, turkish, not ASIDE.search(fold(text))
    for part, ending in pieces(text):
        low, where = fold(part), named_in(part, is_it, name) if is_it else None
        first = bool(where) and (turkish or len(re.split(r"\b(?:but|while)\b", low[:where[0]])[-1].split()) < 5) and not SOMEBODY_ELSE.match(low[where[1]:])
        if first:
            topic = topic or not signs and not low[:where[0]].strip() and len(low[where[1]:].split()) < (6 if ending == ":" else 3)
        ours = first or topic or not where and (ours and (turkish or len(low.split()) < 6 or STILL_IT.match(low)))
        if part.rstrip().endswith("?") and not re.match(r"\W*why\b", low) and "neden" not in low:
            continue
        main = AGAINST.sub("", low)
        if re.search(r"\bragmen\b", main):
            main = main.split("ragmen", 1)[1]
            where = where if where and low.find(main) <= where[0] else None
            where = (where[0] - low.find(main), where[1] - low.find(main)) if where else None
        for m, why, words in HAPPENS + (OF_COMPANY + OPINION if is_it else OF_ECONOMY):
            hit = words.search(main)
            if not hit or GUESS.search(CLAUSE.split(main[:hit.start()])[-1]) or (GUESS_AFTER if turkish else NOT_SURE).search(main[hit.end():]):
                continue
            beside = where and 0 <= hit.start() - where[1] < 3             # "puts Microsoft under scrutiny"
            if is_it and not (beside or ours and (not where or topic or turkish or where[0] < hit.end()) or where and where[0] >= hit.start() and why in BEHIND):
                continue
            if is_it and where and why.startswith("price target") and where[0] >= hit.end() and not topic and not re.match(r"\s*(on|for|of)\b", main[hit.end():]):
                continue
            if is_it and where and where[0] - hit.end() > (5 if why == "a problem" else 30):       # "a problem for Apple", not "pressure from Apple"
                continue
            aside = ASIDE.search(main)
            main_point = main_point or not aside or hit.start() < aside.start()
            signs.append((m, why, 0 if why.startswith("analysts") else 2, hit.start()))
        t = TARGETS.search(main)
        if t and (not is_it or where or ours):
            to, was = (float(x.replace(",", "").rstrip(".") or 0) for x in t.groups())
            if to != was:
                signs.append((1 if to > was else -1, "price target " + ("raised" if to > was else "cut"), 2, t.start()))
        if is_it and not ours:
            last = None
            continue
        at = 0
        for clause in CLAUSE.split(main):
            begin = main.find(clause, at)
            at = begin + len(clause)
            if where and where[0] >= at and not topic and not turkish:         # it is only named further on
                continue
            us = (where[0] - begin, where[1] - begin) if where and begin <= where[0] < at else (-99, -99) if is_it else None
            got, last = moved(clause, COMPANY if is_it else ECONOMY, us, last, turkish)
            signs += [(m, why, 1, begin) for m, why in got]
            main_point = main_point or bool(got) and not (ASIDE.search(main) and ASIDE.search(main).start() < begin)
    signs = [s for s in signs if s[2]] or signs
    good, bad = (max((s for s in signs if s[0] * side > 0), key=lambda s: (s[2] and abs(s[0]), s[2], -s[3]), default=None) for side in (1, -1))
    if not signs or not main_point:          # "impresses everybody even as growth slows": that isn't what it is about
        return None
    if good and bad:
        left = good[0] + bad[0]
        return (0, "good and bad at once") if not left else (1, good[1]) if left > 0 else (-1, bad[1])
    # The strongest sign gives the level; what happened says more about why than what moved, and the first of them more than the others
    level = (good or bad)[0]
    return level, max(signs, key=lambda s: (s[2], abs(s[0]), -s[3]))[1]
