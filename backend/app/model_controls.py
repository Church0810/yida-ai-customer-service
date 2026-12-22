"""Local capability preferences cannot grant cloud authorization."""
from app import storage as s
from app.contracts import DTO

KEY='model-controls'

class ModelControls(DTO):
    text_enabled: bool = True
    vision_enabled: bool = True

def read(db):
    with db.transaction() as c:row=s.get(c,s.shops,KEY)
    return ModelControls.model_validate(row['payload'] if row else {}).model_dump()

def save(db,body,actor):
    value=body.model_dump()
    with db.transaction() as c:
        if s.get(c,s.shops,KEY):s.update(c,s.shops,KEY,payload=value)
        else:s.insert(c,s.shops,id=KEY,payload=value)
        s.insert(c,s.audit_events,actor=actor,action='model_controls_update',object_id=KEY,payload=value)
    return value
