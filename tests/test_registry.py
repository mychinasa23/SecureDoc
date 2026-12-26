from crypto import registry

def _make_chain(n=3):
    entries = []
    prev = registry.GENESIS_HASH
    for i in range(n):
        entry = {
            'id': i + 1,
            'owner_id': 100 + i,
            'copy_id': f'copy{i}',
            'original_hash': f'orig{i}',
            'marked_hash': f'mark{i}',
            'content_hash': f'content{i}',
            'signature': f'sig{i}',
            'public_key': f'pub{i}',
            'created_at': f'2026-10-2{i}T10:00:00+00:00',
            'prev_hash': prev,
        }
        entry['entry_hash'] = registry.entry_hash(prev, entry)
        prev = entry['entry_hash']
        entries.append(entry)
    return entries

def test_chain_ok():
    ok, bad_id = registry.verify_chain(_make_chain())
    assert ok and bad_id is None

def test_chain_detects_edit():
    chain = _make_chain()
    chain[1]['original_hash'] = 'подмена'
    ok, bad_id = registry.verify_chain(chain)
    assert not ok and bad_id == 2

def test_chain_detects_removed_entry():
    chain = _make_chain()
    del chain[1]
    ok, bad_id = registry.verify_chain(chain)
    assert not ok and bad_id == 3
