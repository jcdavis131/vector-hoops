import json,pathlib
R=pathlib.Path(__file__).resolve().parents[1]
def test_manifest_honest():
 m=json.loads((R/'assets/emb_v7_manifest.json').read_text())
 assert m['status']=='shadow' and m['promotion']=='not_proven'
 assert m['rows']==12966 and m['dim']==64 and m['cluster_namespace']=='v7.k8.*'
 assert m['artifact']['retrieved'] is False  # flip only with sha-verified bundle
def test_flag_fail_closed():
 s=(R/'assets/model-flag.js').read_text()
 assert 'v7shadow' in s and 'champion' in s and 'vh.model' in s
 assert 'shadow unavailable' in s.lower() or 'Shadow unavailable' in s
 assert "m.rows!==12966" in s
def test_model_card():
 s=(R/'models/emb-v7.html').read_text()
 assert '0.4549' in s or '.4549' in s
 assert 'not proven' in s.lower()
