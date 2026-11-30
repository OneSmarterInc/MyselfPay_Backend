import logging
import hashlib
import os
from read_cache import ReadCache
import psycopg
from rest_framework.response import Response
from rest_framework.views import APIView
import chr_index

log = logging.getLogger(__name__)
comparisons = ReadCache(ttl=60, limit=64)


class CHRIndexView(APIView):
    def get(self, request):
        try:
            query=request.query_params.dict()
            key_query=dict(query)
            if query.get('view')=='hospitals' and (chr_index.money(query.get('threshold')) or 0)>0:
                # Explicit threshold makes modality references irrelevant to this summary.
                key_query.pop('mri',None);key_query.pop('ct',None)
            source=hashlib.sha256(os.getenv('CHR_DATABASE_URL','').encode()).hexdigest()
            key=(source,tuple(sorted(key_query.items())))
            return Response(comparisons.get(key,lambda:chr_index.compare(query)))
        except ValueError as error:
            return Response({'error': str(error)}, status=400)
        except (psycopg.Error, RuntimeError):
            # Never expose connection strings, credentials or database exceptions.
            log.warning('CHR comparison database unavailable')
            return Response({'error': 'Hospital comparison is temporarily unavailable. Please try again.'}, status=503)
