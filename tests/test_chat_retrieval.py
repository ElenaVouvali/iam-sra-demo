"""Source identity, retrieval provenance and non-authority boundary checks."""
from iam_sra.chat_retrieval import retrieve_chat_context
from iam_sra.conversation_corpus import load_corpus


def test_rag_is_profile_contextual_bounded_and_provenance_preserving():
    collection=load_corpus()
    result=retrieve_chat_context(collection,'citizen','short','noise effects, measured levels and sleep',limit=2)
    assert result['status']=='retrieved'
    assert len(result['passages'])<=2
    assert all(row.get('source',{}).get('document') and row.get('source',{}).get('locator')
               and row.get('source',{}).get('sha256') for row in result['passages'])
    assert all(row.get('source_type')=='methodological_guidance' for row in result['guidance'])


def test_rag_unavailable_is_not_a_permission_or_interview_stop():
    result=retrieve_chat_context(None,'citizen','short','nesting birds and wildlife')
    assert result=={'guidance':[],'passages':[],'status':'corpus_unavailable'}


def test_chat_retrieval_abstains_when_lexical_rank_has_no_overlap(monkeypatch):
    import iam_sra.chat_retrieval as retrieval
    monkeypatch.setattr(retrieval,'explanation_collection',lambda _: {'passages':[
        {'id':'p1','search_text':'measured residential noise and aircraft sound'}]})
    result=retrieve_chat_context({'fixture':True},None,'short','Coimbra hospital participation',limit=2)
    assert result['passages']==[]
    assert result['status']=='no_applicable_source'


def test_chat_retrieval_keeps_a_lexically_relevant_registered_passage(monkeypatch):
    import iam_sra.chat_retrieval as retrieval
    passage={'id':'p1','search_text':'measured residential noise and aircraft sound',
        'source_status':'registered','source':{'document':'FN source','locator':'p. 1','sha256':'a'*64},
        'permitted_use':['explanation']}
    monkeypatch.setattr(retrieval,'explanation_collection',lambda _: {'passages':[passage]})
    result=retrieve_chat_context({'fixture':True},None,'short','residential noise measurement',limit=2)
    assert [row['id'] for row in result['passages']]==['p1']
    assert result['passages'][0]['source']['sha256']=='a'*64
