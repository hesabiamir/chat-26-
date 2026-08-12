from focused_qa import split_logical_sections, focus_relevant_excerpt, question_profile
from deep_rag import analyze_query, canonical_domain_concepts, semantic_alignment

HIRING = """شرایط استخدام راننده:
1- حداقل سن ۲۲ سال
2- گواهینامه معتبر
3- کارت ملی
4- کارت خودرو
5- بیمه معتبر
6- عدم سوءپیشینه موثر
7- گوشی هوشمند
8- شماره شبا
9- احراز نشانی
10- تایید آموزش اولیه

قوانین سلب سرویس:
در شرایط خاص طبق محدوده عمل شود.
"""

ZONES = """محدوده بازار:
فاصله مجاز ۵ کیلومتر است. اگر فاصله ۹ کیلومتر باشد سرویس قابل سلب است.

شمال شرق:
فاصله مجاز ۱۲ کیلومتر است.

جنوب غرب:
فاصله مجاز ۱۵ کیلومتر است.
"""

def test_hiring_list_stays_one_logical_section():
    sections=split_logical_sections(HIRING)
    hiring=next(x for x in sections if 'شرایط استخدام راننده' in x)
    assert '1- حداقل سن' in hiring
    assert '10- تایید آموزش اولیه' in hiring

def test_broad_hiring_question_returns_all_ten_items_only():
    answer=focus_relevant_excerpt('استخدام راننده به چه مواردی نیاز داره؟',HIRING,max_chars=1800,max_sections=3)
    for n in range(1,11): assert f'{n}-' in answer
    assert 'قوانین سلب سرویس' not in answer

def test_hiring_paraphrase_classified_as_collection():
    profile=question_profile('استخدام راننده به چه مواردی نیاز داره؟')
    plan=analyze_query('استخدام راننده به چه مواردی نیاز داره؟')
    assert profile['scope']=='collection'
    assert plan.scope=='collection'
    assert plan.answer_shape=='list'
    assert 'topic:recruitment' in canonical_domain_concepts('استخدام راننده به چه مواردی نیاز داره؟')

def test_specific_market_decision_excludes_sibling_regions():
    q='تو محدوده بازار سرویس ۹ کیلومتره، سلبش کنم یا نه؟'
    answer=focus_relevant_excerpt(q,ZONES,max_chars=1800,max_sections=6)
    assert 'محدوده بازار' in answer
    assert '۹ کیلومتر' in answer
    assert 'شمال شرق' not in answer
    assert 'جنوب غرب' not in answer
    assert question_profile(q)['answer_shape']=='decision'

def test_recruitment_alignment_beats_unrelated_revocation_rule():
    q='استخدام راننده به چه مواردی نیاز داره؟'
    good=semantic_alignment(q,'شرایط استخدام راننده شامل مدارک و الزامات ثبت نام است.')
    bad=semantic_alignment(q,'راننده برای سلب سرویس باید قانون محدوده را بررسی کند.')
    assert good['score'] > bad['score']

def test_chunk_text_keeps_peer_topics_separate_and_repeats_long_parent_heading():
    import main
    source = HIRING + "\n" + ZONES
    chunks = main.chunk_text(source, size=900, overlap=0)
    hiring_chunks = [c for c in chunks if 'شرایط استخدام راننده' in c]
    assert hiring_chunks
    assert all('شمال شرق' not in c and 'جنوب غرب' not in c for c in hiring_chunks)
    market_chunks = [c for c in chunks if 'محدوده بازار' in c]
    assert market_chunks
    assert all('شمال شرق' not in c and 'جنوب غرب' not in c for c in market_chunks)


def test_specific_retrieval_does_not_expand_spatial_neighbors_in_source_code():
    from pathlib import Path
    source = Path('main.py').read_text(encoding='utf-8')
    assert 'neighbor_radius=0' in source
    assert "neighbor_radius=min(RETRIEVAL_NEIGHBOR_CHUNKS,2)" not in source
