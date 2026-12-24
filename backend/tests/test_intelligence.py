from datetime import datetime, timezone
from app.api.routes.intelligence import domain_intelligence
from app.models.entities import DeliveryEvent

class ScalarResult:
    def all(self): return []
class FakeDB:
    def execute(self, query):
        class R:
            def all(self): return [('person@example.com','delivery'),('bad@example.com','hard_bounce'),('bad@example.com','complaint')]
        return R()

def test_domain_intelligence_aggregates_feedback():
    result=domain_intelligence(30,FakeDB())
    domains={x['domain']:x for x in result['domains']}
    assert domains['example.com']['events']['delivery']==1
    assert domains['example.com']['events']['hard_bounce']==1
    assert domains['example.com']['events']['complaint']==1
    assert domains['example.com']['health']=='critical'

def test_domain_intelligence_rejects_invalid_window():
    from fastapi import HTTPException
    try: domain_intelligence(0,FakeDB())
    except HTTPException as exc: assert exc.status_code==400
    else: assert False
