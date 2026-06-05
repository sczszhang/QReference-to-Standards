"""Check what's in the QMD index."""
import sys
sys.path.insert(0, '.')
from app.services.document_indexer import DocumentIndexer

indexer = DocumentIndexer()
all_results = indexer.search_chunks('的', top_k=500)

from collections import Counter
c = Counter(r['doc_type'] for r in all_results)
print('doc_type distribution:', dict(c))

doc_codes = set(r['doc_code'] for r in all_results)
print('unique docs in QMD:', len(doc_codes))

for code in sorted(doc_codes):
    types = set(r['doc_type'] for r in all_results if r['doc_code'] == code)
    print(f'  {repr(code)}: {types}')

# Check if any '范文' is in QMD
fanwen = [r for r in all_results if r['doc_type'] == '范文']
print(f'范文 entries: {len(fanwen)}')
if not fanwen:
    # List what doc_types exist
    print('Available doc_types:', set(r['doc_type'] for r in all_results))
