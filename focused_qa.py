from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Callable, Any

_PERSIAN_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
_STOPWORDS = {
    'از','به','در','با','برای','و','یا','که','را','این','آن','اون','یک','یه','چی','چه','چطور','چگونه',
    'کدام','است','هست','هستم','هستند','بود','شد','شود','می','من','شما','ما','لطفا','لطفاً','درباره','مورد',
    'بگو','بده','کن','کرد','آیا','روی','تا','هم','لطفاً','لطفا','رو','برام','میخوام','می‌خوام'
}
_ATTRIBUTE_LABELS = {
    'طول','عرض','ارتفاع','وزن','ظرفیت','حداکثر وزن','حداقل وزن','تعداد','قطر','ضخامت','نرخ','مبلغ','هزینه',
    'زمان','مدت','مقصد','مبدا','مبدأ','واحد','توضیح','شرط','تبصره','استثنا','مدرک','مدارک'
}
_DIMENSION_TERMS = {'ابعاد','طول','عرض','ارتفاع','اندازه','سایز','متر','سانتی متر','سانتیمتر','cm','mm'}
_COLLECTION_PATTERNS = (
    r'\bهمه\b', r'\bتمام\b', r'کامل', r'فهرست', r'لیست', r'چه\s+موارد', r'چه\s+چیز',
    r'به\s+چه\s+مواردی\s+نیاز', r'موارد\s+لازم', r'شرایط\s+.+(?:چیست|چیه|بگو|لازم)',
    r'مدارک\s+.+(?:چیست|چیه|لازم|نیاز)', r'الزامات', r'مراحل\s+.+(?:چیست|چیه|بگو)',
    r'برای\s+.+\s+چه\s+چیز(?:ی|هایی)?\s+لازم',
)
_DECISION_PATTERNS = (
    r'سلب\w*\s+کن', r'لغو\w*\s+کن', r'کنسل\w*\s+کن', r'انجام\s+بدم', r'انجام\s+بدهم', r'بزنم',
    r'مجاز(?:ه|\s+است)?', r'می\s*(?:شه|شود|تونم|توانم)', r'باید\s+.+\s+(?:کنم|بدم|بدهم)',
    r'قبول\s+کن', r'رد\s+کن',
)
_LIST_ITEM_RE = re.compile(r'^\s*(?:(?:\d+|[۰-۹]+)\s*[\).\-–—:：]|[•▪◦●○*-])\s*\S+')


def _norm(value: str) -> str:
    text = unicodedata.normalize('NFKC', str(value or '')).lower().translate(_PERSIAN_DIGITS)
    text = text.replace('\u200c', ' ').replace('ي','ی').replace('ك','ک')
    text = re.sub(r'[\u064b-\u065f\u0670\u06d6-\u06ed]', '', text)
    text = re.sub(r'[^\w\u0600-\u06ff]+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def _tokens(value: str) -> list[str]:
    return [token for token in _norm(value).split() if len(token) >= 2 and token not in _STOPWORDS]


def _label_of(line: str) -> str:
    match = re.match(r'^\s*([^:：]{1,70})[:：]', line.strip())
    return _norm(match.group(1)) if match else ''


def _is_list_item(line: str) -> bool:
    return bool(_LIST_ITEM_RE.match(str(line or '')))


def _is_heading(line: str) -> bool:
    clean = line.strip(' \t-*•–—')
    if not clean or len(clean) > 150:
        return False
    label = _label_of(clean)
    if label in _ATTRIBUTE_LABELS:
        return False
    if clean.endswith((':', '：')):
        return True
    # Numbered lines are list children by default. They become independent sections
    # only when no parent topic is available in split_logical_sections().
    if re.match(r'^(?:#{1,6}\s+|(?:بخش|فصل|موضوع|عنوان|ماده|سؤال|سوال)\s+)', clean):
        return True
    if label and len(label.split()) <= 8 and any(key in label for key in ('ابعاد','نیسان','پیکان','خاور','اریسان','وانت','کنسلی','توقف','انحراف','ظرفیت','استخدام','استخدام راننده','سلب سرویس','محدوده')):
        return True
    return False


def _looks_like_parent_heading(line: str, next_line: str = '') -> bool:
    clean=line.strip(' \t-*•–—')
    if not clean or _is_list_item(clean) or len(clean)>100:
        return False
    if _is_heading(clean):
        return True
    if re.search(r'[.!؟؛]$',clean):
        return False
    words=_norm(clean).split()
    if not (1 <= len(words) <= 10):
        return False
    nxt=str(next_line or '').strip()
    if _is_list_item(nxt):
        return True
    nxt_label=_label_of(nxt)
    if nxt_label in _ATTRIBUTE_LABELS:
        return True
    # Short noun-like topic followed by a detailed line is commonly a heading in
    # pasted manager training (e.g. «شرایط استخدام» without a colon).
    if nxt and len(nxt) > len(clean) + 8 and not re.search(r'[؟!?]$',clean):
        if any(k in _norm(clean) for k in ('شرایط','مدارک','استخدام','محدوده','سلب','کنسلی','ابعاد','قوانین','قانون','مراحل','فرایند','فرآیند','ضوابط','تعرفه')):
            return True
    return False


def question_profile(question: str) -> dict[str, Any]:
    """Deterministic scope/shape classifier used before any model call.

    It does not answer the question. It only controls how much evidence may be kept.
    """
    q=_norm(question)
    has_number=bool(re.search(r'\b\d+(?:[.,]\d+)?\b',q))
    decision=any(re.search(p,q) for p in _DECISION_PATTERNS)
    procedure=any(term in q for term in ('مراحل','مرحله','روش','فرایند','فرآیند','چطور','چگونه'))
    comparison=any(term in q for term in ('مقایسه','تفاوت','فرق','کدام','کدوم'))
    collection=any(re.search(p,q) for p in _COLLECTION_PATTERNS)
    # Generic requirement wording is a collection even without the literal word «همه».
    if ('شرایط' in q or 'مدارک' in q or 'الزامات' in q) and not decision and not has_number:
        collection=True
    if re.search(r'به\s+چه\s+مواردی\s+نیاز',q) or re.search(r'چه\s+مواردی\s+لازم',q):
        collection=True
    if decision:
        shape='decision'; scope='specific'
    elif comparison:
        shape='comparison'; scope='specific'
    elif procedure:
        shape='procedure'; scope='collection' if collection else 'focused'
    elif collection:
        shape='list'; scope='collection'
    else:
        shape='fact'; scope='specific' if has_number else 'focused'
    return {
        'scope':scope,'answer_shape':shape,'collection_requested':bool(collection),
        'decision_requested':bool(decision),'has_numeric_constraint':has_number,
    }


def adaptive_focus_limits(question: str, *, max_chars: int, max_sections: int) -> tuple[int,int]:
    profile=question_profile(question)
    if profile['scope']=='collection':
        # A ten-item policy must not become three chunks simply because the old
        # generic context budget was three sections.
        return max(max_chars, 8000), max(max_sections, 20)
    if profile['scope']=='specific' or profile['answer_shape'] in {'decision','comparison'}:
        return max(max_chars, 1800), min(max_sections, 2)
    return max_chars,max_sections


def _split_long_section(section: str, max_len: int = 3600) -> list[str]:
    section = section.strip()
    if len(section) <= max_len:
        return [section] if section else []
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    heading = lines[0] if lines and (_is_heading(lines[0]) or _looks_like_parent_heading(lines[0], lines[1] if len(lines)>1 else '')) else ''
    body_lines=lines[1:] if heading else lines
    out=[];current=heading
    for line in body_lines:
        candidate=f'{current}\n{line}'.strip() if current else line
        # Keep list rows intact. Split only when the section is genuinely large.
        if current and len(candidate)>max_len:
            out.append(current.strip())
            current=f'{heading}\n{line}'.strip() if heading else line
        else:
            current=candidate
    if current.strip(): out.append(current.strip())
    return out


def split_logical_sections(text: str) -> list[str]:
    """Split text by semantic topic while preserving child lists under their parent.

    Important invariant: ``شرایط استخدام`` followed by 10 numbered rows is returned
    as one logical section, not eleven unrelated fragments.
    """
    raw = re.sub(r'\r\n?', '\n', str(text or '')).strip()
    if not raw:
        return []
    lines=raw.split('\n')
    sections=[];current=[];parent_heading=False

    def next_nonblank(index: int) -> str:
        for j in range(index+1,len(lines)):
            value=lines[j].strip()
            if value: return value
        return ''

    def flush() -> None:
        nonlocal current,parent_heading
        value='\n'.join(x for x in current if x.strip()).strip()
        if value: sections.extend(_split_long_section(value))
        current=[];parent_heading=False

    for idx,raw_line in enumerate(lines):
        line=raw_line.strip()
        if not line:
            # Blank lines inside a parent list do not terminate the topic.
            if current and not parent_heading:
                flush()
            continue
        label=_label_of(line)
        list_item=_is_list_item(line)
        parent=_looks_like_parent_heading(line,next_nonblank(idx))
        heading=_is_heading(line)

        if label in _ATTRIBUTE_LABELS and current:
            current.append(line);continue
        if list_item and current and parent_heading:
            current.append(line);continue
        if parent or heading:
            if current: flush()
            current=[line]
            parent_heading=True
            continue
        if list_item and not current:
            current=[line];parent_heading=False;continue
        if list_item and current and not parent_heading:
            flush();current=[line];continue
        current.append(line)
    flush()

    merged=[];idx=0
    while idx<len(sections):
        value=sections[idx].strip()
        if value.endswith((':','：')) and idx+1<len(sections):
            value=f'{value}\n{sections[idx+1].strip()}'.strip();idx+=1
        merged.append(value);idx+=1
    return [x for x in merged if x]


def _local_score(question: str, section: str) -> float:
    q_tokens=_tokens(question);s_tokens=_tokens(section)
    if not q_tokens or not s_tokens:return 0.0
    s_set=set(s_tokens)
    exact=sum(1 for token in q_tokens if token in s_set)/len(q_tokens)
    fuzzy_total=0.0
    for token in q_tokens:
        if token in s_set:fuzzy_total+=1.0;continue
        best=0.0
        for candidate in s_tokens:
            if abs(len(token)-len(candidate))>4:continue
            best=max(best,SequenceMatcher(None,token,candidate).ratio())
        if best>=0.70:fuzzy_total+=best*0.78
    fuzzy=fuzzy_total/len(q_tokens)
    q_norm=_norm(question);s_norm=_norm(section)
    phrase=0.18 if len(q_norm)>=5 and q_norm in s_norm else 0.0
    first=section.splitlines()[0] if section.splitlines() else section
    heading_tokens=set(_tokens(first));heading_overlap=sum(1 for token in q_tokens if token in heading_tokens)/len(q_tokens)
    score=exact*0.46+fuzzy*0.26+heading_overlap*0.28+phrase
    if 'ابعاد' in q_norm or any(term in q_norm for term in ('طول','عرض','ارتفاع','اندازه','سایز')):
        if any(term in s_norm for term in _DIMENSION_TERMS):score+=0.18
        if re.search(r'\b\d+(?:[.,]\d+)?\s*(?:x|×|در|متر|سانتی|سانت|cm|mm)',s_norm):score+=0.10
    # Exact heading discriminators (market/region/name/topic) should dominate a
    # generic rule body that merely repeats words such as «سلب سرویس».
    q_set=set(q_tokens);h_set=set(_tokens(first))
    distinctive={x for x in q_set if len(x)>=3 and x not in {'راننده','سرویس','شرایط','مورد','موارد','قانون','قوانین'}}
    if distinctive:
        hit=len(distinctive & h_set)/len(distinctive)
        score += 0.24*hit
    return min(1.7,score)


def _has_specific_subject(question: str) -> bool:
    q=_norm(question)
    return any(subject in q for subject in ('نیسان','پیکان','خاور','اریسان','آریسان','وانت','کفی دار','کفی‌دار'))


def focus_relevant_excerpt(question: str,text: str,*,max_chars: int=2200,max_sections: int=3,score_fn: Callable[[str,str],float]|None=None) -> str:
    source=str(text or '').strip()
    if not source:return ''
    max_chars,max_sections=adaptive_focus_limits(question,max_chars=max_chars,max_sections=max_sections)
    profile=question_profile(question)
    sections=split_logical_sections(source)
    if not sections:return source[:max_chars].strip()
    scorer=score_fn or _local_score
    scored=[]
    for idx,section in enumerate(sections):
        local=_local_score(question,section)
        try: external=float(scorer(question,section)) if score_fn else local
        except Exception: external=local
        score=max(local,external)
        if section.rstrip().endswith((':','：')):score*=0.45
        if re.search(r'\d|[۰-۹]',section):score+=0.025
        scored.append((score,idx,section))
    scored.sort(key=lambda item:(-item[0],item[1]))
    if not scored:return source[:max_chars].strip()
    best_score=scored[0][0]
    subject_specific=_has_specific_subject(question)
    if profile['scope']=='collection': threshold=max(0.08,best_score*0.45)
    elif profile['scope']=='specific': threshold=max(0.14,best_score*0.78)
    else: threshold=max(0.10,best_score*(0.68 if subject_specific else 0.60))
    chosen=[]
    for score,idx,section in scored:
        if len(chosen)>=max_sections:break
        if chosen and score<threshold:continue
        chosen.append((idx,section,score))
        if profile['scope']=='specific' and len(chosen)>=1:
            # Keep one exact sibling. A directly adjacent exception/note can be
            # appended below when it explicitly belongs to this rule.
            break
    if not chosen:chosen=[(scored[0][1],scored[0][2],scored[0][0])]

    if profile['scope']=='specific':
        idx=chosen[0][0]
        if idx+1<len(sections):
            nxt=sections[idx+1].strip();head=_norm(nxt.splitlines()[0] if nxt else '')
            if any(head.startswith(x) for x in ('تبصره','استثنا','نکته','شرط')) and _local_score(question,nxt)>=best_score*0.40:
                chosen.append((idx+1,nxt,_local_score(question,nxt)))

    chosen.sort(key=lambda item:item[0])
    output=[];used=0
    for _idx,section,_score in chosen:
        candidate=section.strip()
        if not candidate:continue
        projected=used+(2 if output else 0)+len(candidate)
        if output and projected>max_chars:break
        if not output and len(candidate)>max_chars:
            candidate=candidate[:max_chars].rsplit(' ',1)[0].rstrip()
        output.append(candidate);used+=len(candidate)+(2 if output else 0)
    result='\n\n'.join(output).strip()
    if result.endswith((':','：')):
        first_idx=chosen[0][0]
        if first_idx+1<len(sections):
            tail=sections[first_idx+1].strip()
            if tail: result=f'{result}\n{tail}'.strip()[:max_chars]
    return result or source[:max_chars].strip()


def has_dangling_label(text: str) -> bool:
    value=str(text or '').rstrip()
    if not value:return True
    return value.endswith((':','：','،',',','-','—'))
