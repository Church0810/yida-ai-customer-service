"""Versioned business contracts; no storage, model calls or implicit business defaults."""
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_-]+$')]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

class DTO(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

class ConversationState(StrEnum):
    AI = 'ai'
    WAITING = 'waiting_human'
    HUMAN = 'human'
    ENDED = 'ended'

class JobState(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    INTERRUPTED = 'interrupted'

class Verdict(StrEnum):
    ELIGIBLE = 'eligible'
    INELIGIBLE = 'ineligible'
    NEED_INFO = 'need_info'
    REVIEW = 'human_review'

class Truth(StrEnum):
    MET = 'met'
    NOT_MET = 'not_met'
    UNKNOWN = 'unknown'
    CONFLICT = 'conflict'

class Fact(DTO):
    value: str | float | bool | None = None
    source: Literal['user', 'image', 'admin']
    source_id: Identifier
    context_version: int = Field(ge=1)
    conflict: bool = False

class InquiryItem(DTO):
    item_id: Identifier
    product_id: Identifier
    subject_id: Identifier
    facts: dict[str, Fact] = Field(default_factory=dict, max_length=30)
    attachment_ids: list[Identifier] = Field(default_factory=list, max_length=3)
    supplement_round: int = Field(default=0, ge=0, le=1)

class Question(DTO):
    request_id: UUID
    context_version: int = Field(ge=1)
    text: str = Field(default='', max_length=4000)
    items: list[InquiryItem] = Field(default_factory=list, max_length=3)
    attachment_ids: list[Identifier] = Field(default_factory=list, max_length=3)

    @model_validator(mode='after')
    def associations(self):
        if not self.text.strip() and not self.attachment_ids:
            raise ValueError('empty_message')
        if len({i.item_id for i in self.items}) != len(self.items):
            raise ValueError('duplicate_item')
        if len(set(self.attachment_ids)) != len(self.attachment_ids):
            raise ValueError('duplicate_attachment')
        for i in self.items:
            if not set(i.attachment_ids) <= set(self.attachment_ids):
                raise ValueError('attachment_not_in_request')
            if any(f.context_version > self.context_version for f in i.facts.values()):
                raise ValueError('future_fact')
        return self

class ItemsUpdate(DTO):
    context_version: int = Field(ge=1)
    items: list[InquiryItem] = Field(max_length=3)

class ImageBinding(DTO):
    item_id: Identifier
    box: tuple[float,float,float,float] | None = None

    @model_validator(mode='after')
    def box_valid(self):
        if self.box and not (0<=self.box[0]<self.box[2]<=1 and 0<=self.box[1]<self.box[3]<=1):
            raise ValueError('invalid_image_region')
        return self

class AttachmentBindings(DTO):
    context_version: int = Field(ge=1)
    bindings: list[ImageBinding] = Field(min_length=1,max_length=10)

    @model_validator(mode='after')
    def unique_items_and_regions(self):
        if len({b.item_id for b in self.bindings})!=len(self.bindings):raise ValueError('duplicate_binding')
        if len(self.bindings)>1 and any(b.box is None for b in self.bindings):raise ValueError('multi_item_regions_required')
        return self

class Citation(DTO):
    source_type: Literal['knowledge','product'] = 'knowledge'
    knowledge_id: Identifier
    version: int = Field(ge=1)
    title: ShortText
    excerpt: str = Field(min_length=1, max_length=4000)
    effective_at: datetime
    source: ShortText

    @model_validator(mode='after')
    def timezone(self):
        if self.effective_at.tzinfo is None:
            raise ValueError('timezone_required')
        return self

class Observation(DTO):
    image_id: Identifier
    item_id: Identifier | None = None
    video_frame_id: Identifier | None = None
    timestamp_seconds: float | None = Field(default=None,ge=0)
    findings: list[Literal['damage','stain','no_clear_defect','unknown']] = Field(min_length=1)
    location: str = Field(default='', max_length=500)
    description: str = Field(max_length=2000)
    needs_more_images: bool
    conflict: bool = False

    @model_validator(mode='after')
    def coherent(self):
        if any(f in ('damage','stain') for f in self.findings) and not self.needs_more_images and (not self.location.strip() or not self.description.strip()):
            raise ValueError('visible_defect_requires_location_and_evidence')
        if len(set(self.findings))!=len(self.findings) or ('no_clear_defect' in self.findings and len(self.findings)!=1):
            raise ValueError('conflicting_findings')
        if 'unknown' in self.findings and (len(self.findings) != 1 or not self.needs_more_images):
            raise ValueError('unknown_observation_requires_more_images')
        return self

class ConditionCheck(DTO):
    field: Identifier
    result: Truth
    explanation: str = Field(max_length=1000)

class Decision(DTO):
    status: Verdict
    reason: str = Field(min_length=1, max_length=2000)
    checks: list[ConditionCheck] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    review_available: bool = True
    decisive_fields: list[Identifier] = Field(default_factory=list)
    decisive_basis: Literal['necessary_condition','exclusion'] = 'necessary_condition'

    @model_validator(mode='after')
    def evidence(self):
        if self.status in (Verdict.ELIGIBLE, Verdict.INELIGIBLE) and not self.citations:
            raise ValueError('definitive_decision_requires_policy')
        if self.status == Verdict.INELIGIBLE:
            if any(c.result==Truth.CONFLICT for c in self.checks):raise ValueError('conflict_is_not_denial')
            decisive_result=Truth.MET if self.decisive_basis=='exclusion' else Truth.NOT_MET
            decisive={c.field for c in self.checks if c.result==decisive_result}
            if self.decisive_fields and not set(self.decisive_fields)<=decisive:raise ValueError('decisive_condition_not_proven')
            if any(c.result==Truth.UNKNOWN for c in self.checks) and not self.decisive_fields:raise ValueError('unknown_is_not_denial')
        return self

class VideoDefect(DTO):
    finding: Literal['damage','stain']
    location: str
    timestamps: list[float] = Field(default_factory=list)

class ItemResult(DTO):
    item_id: Identifier
    product_id: Identifier
    subject_id: Identifier
    status: Literal['answered','need_info','human_review','failed']
    body: str = Field(max_length=6000)
    citations: list[Citation] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    video_defects: list[VideoDefect] = Field(default_factory=list)
    exchange: Decision | None = None
    return_goods: Decision | None = None
    size_recommendations: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list, max_length=2)
    error_code: str | None = None

class GeneralResult(DTO):
    status: Literal['answered','need_info','failed']
    body: str = Field(min_length=1,max_length=6000)
    citations: list[Citation] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list,max_length=2)
    error_code: str | None = None

class ModerationTerm(DTO):
    term: str = Field(min_length=1,max_length=80)
    level: Literal['BLOCK','WARN']
    category: ShortText

class Answer(DTO):
    request_id: UUID
    message_id: Identifier
    context_version: int = Field(ge=1)
    conversation_state: ConversationState
    items: list[ItemResult] = Field(default_factory=list)
    general: GeneralResult | None = None
    general_only: bool = False
    moderation: Literal['PASS','WARN','BLOCK'] = 'PASS'
    injection_blocked: bool = False
    execution_mode: Literal['rules','offline_mock','cloud']

    def validate_for(self, question: Question):
        if self.request_id != question.request_id or self.context_version != question.context_version:
            raise ValueError('request_mismatch')
        original = {i.item_id: i for i in question.items}
        if self.general_only != (not original) or (self.general is not None) != (not original):
            raise ValueError('general_channel_mismatch')
        if len(self.items) != len(original) or {i.item_id for i in self.items} != set(original):
            raise ValueError('item_mismatch')
        for item in self.items:
            parent = original[item.item_id]
            if (parent.product_id,parent.subject_id) != (item.product_id,item.subject_id):
                raise ValueError('subject_mismatch')
            for observation in item.observations:
                if observation.item_id != item.item_id or observation.image_id not in parent.attachment_ids:
                    raise ValueError('cross_item_observation')
        return self

class SizeRow(DTO):
    size: ShortText
    measurements: dict[str, float] = Field(min_length=1)

class SizeRule(DTO):
    size: ShortText
    ranges: dict[str, tuple[float,float]] = Field(min_length=1)
    preference: Literal['any','fitted','relaxed'] = 'any'
    source: ShortText

    @model_validator(mode='after')
    def ranges_valid(self):
        if any(lo > hi or lo < 0 or hi > 300 for lo,hi in self.ranges.values()):
            raise ValueError('invalid_body_range')
        return self

class ProductImage(DTO):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')
    primary: bool = False
    alt: ShortText
    kind: Literal['uploaded','placeholder','photo'] = 'uploaded'
    # Missing legacy provenance stays unknown; never infer a real photograph.
    source: Literal['real','ai_generated','test_fixture'] | None = Field(default=None, exclude_if=lambda v: v is None)
    sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$', exclude_if=lambda v: v is None)
    uploaded_at: datetime | None = Field(default=None, exclude_if=lambda v: v is None)
    uploaded_by: ShortText | None = Field(default=None, exclude_if=lambda v: v is None)


class ProductDraft(DTO):
    sku: Identifier
    name: ShortText
    category: ShortText
    price: Decimal | None = Field(default=None,ge=0,max_digits=12,decimal_places=2,exclude_if=lambda v: v is None)
    attributes: dict[str,str] = Field(default_factory=dict)
    active: bool = True
    measurement_type: Literal['garment','body']
    circumference: Literal['full','half','not_applicable']
    unit: Literal['cm']
    size_rows: list[SizeRow] = Field(default_factory=list)
    size_rules: list[SizeRule] = Field(default_factory=list)
    policy_exception: Literal['inner'] | None = None
    images: list[ProductImage] = Field(default_factory=list, max_length=5)

    @model_validator(mode='after')
    def sizes_valid(self):
        if self.images and (sum(i.primary for i in self.images)!=1 or len({i.id for i in self.images})!=len(self.images)):
            raise ValueError('product_images_require_unique_ids_and_one_primary')
        self.policy_exception = 'inner' if self.category in ('inner','内搭','内搭-打底衫') or self.sku=='YD-003' else None
        names=[r.size for r in self.size_rows]
        if len(set(names))!=len(names):
            raise ValueError('duplicate_size')
        if any(r.size not in names for r in self.size_rules):
            raise ValueError('rule_references_missing_size')
        if any(value<=0 or value>300 for row in self.size_rows for value in row.measurements.values()):
            raise ValueError('invalid_measurement')
        allowed={'height_cm','weight_kg','chest_cm','waist_cm','hip_cm'}
        if any(not set(rule.ranges)<=allowed for rule in self.size_rules):
            raise ValueError('unsupported_body_measurement')
        return self

class KnowledgeKind(StrEnum):
    FAQ = 'faq'
    MATERIAL = 'material'
    POLICY = 'policy'
    SCRIPT = 'script'

class RuleCondition(DTO):
    field: Literal['reason','damage','stain','days_since_delivery','tag_intact','worn','purchase_policy_known','wash_label_removed','washed','original_condition','has_clear_photo','category','is_inner_wear','tried_on','packaging_intact','seam_open']
    op: Literal['eq','ne','between','lte','gte','in','is_true','is_false']
    value: str | bool | float | tuple[float,float] | list[str] = True

    @model_validator(mode='after')
    def typed_value(self):
        if self.op in ('is_true','is_false'):
            if self.field in ('reason','category','days_since_delivery'):raise ValueError('boolean_operator_required')
            self.value=self.op=='is_true'
        elif self.op=='in':
            allowed={'reason':{'size_mismatch','damage','stain','other'},'category':{'top','bottom','coat','inner'}}
            if self.field not in allowed or not isinstance(self.value,list) or not self.value or not set(self.value)<=allowed[self.field]:raise ValueError('invalid_enum_list')
        elif self.op in ('lte','gte'):
            if self.field!='days_since_delivery' or type(self.value) not in (int,float) or not 0<=self.value<=3650:raise ValueError('invalid_numeric_condition')
        elif self.op=='between':
            if self.field!='days_since_delivery' or not isinstance(self.value,tuple) or len(self.value)!=2 or not 0<=self.value[0]<=self.value[1]<=3650:
                raise ValueError('invalid_range_condition')
        elif self.field=='reason':
            if self.value not in ('size_mismatch','damage','stain','other'):
                raise ValueError('invalid_reason')
        elif self.field=='category':
            if self.value not in ('top','bottom','coat','inner'):raise ValueError('invalid_category')
        elif self.field=='days_since_delivery':
            if type(self.value) not in (int,float) or not 0<=self.value<=3650:
                raise ValueError('invalid_days')
        elif type(self.value) is not bool:
            raise ValueError('boolean_condition_required')
        return self

class PolicyRule(DTO):
    action: Literal['exchange','return_goods']
    combine: Literal['all','any']
    conditions: list[RuleCondition] = Field(min_length=1,max_length=20)
    exceptions: list[RuleCondition] = Field(default_factory=list,max_length=20)
    auto_decision: bool = False
    reviewed: bool = False
    review_note: str = Field(default='',max_length=1000)
    scope: Literal['general','inner'] = 'general'
    priority: int = Field(default=0,ge=0,le=100)
    effect: Literal['allow','deny'] = 'allow'
    requires_manual: bool = False
    deny_on: list[Identifier] = Field(default_factory=list,max_length=20)
    review_on: list[Identifier] = Field(default_factory=list,max_length=20)
    # Human-readable restatement of the conditions, for retrieval only. The
    # structured fields above stay the single source for every judgement.
    summary: str = Field(default='',max_length=120)

    @model_validator(mode='after')
    def decisive_conditions(self):
        if self.requires_manual and self.auto_decision:raise ValueError('manual_policy_cannot_auto_decide')
        fields={c.field for c in self.conditions if c.field!='reason'}
        if self.combine!='all' and (self.deny_on or self.review_on):raise ValueError('short_circuit_requires_all')
        if not (set(self.deny_on)|set(self.review_on))<=fields:raise ValueError('decisive_field_missing')
        if set(self.deny_on)&set(self.review_on):raise ValueError('contradictory_short_circuit')
        return self

class ScriptRule(DTO):
    scene: ShortText
    variables: list[ShortText] = Field(default_factory=list)
    forbidden_promises: list[str] = Field(default_factory=list)
    tone: Literal['PRE','AFTER'] | None = None
    trigger: dict[str,str] = Field(default_factory=dict)
    fallback: str = Field(default='',max_length=2000)

class RichBlock(DTO):
    kind: Literal['paragraph','heading','list'] = 'paragraph'
    text: str = Field(max_length=50000)
    bold: bool = False
    italic: bool = False

class KnowledgeDraft(DTO):
    title: ShortText
    kind: KnowledgeKind
    product_id: Identifier | None = None
    body: str = Field(min_length=1,max_length=50000)
    rich_body: list[RichBlock] | None = Field(default=None,max_length=500)
    source: ShortText
    question: str | None = Field(default=None,max_length=1000)
    synonyms: list[str] = Field(default_factory=list,max_length=30)
    policy: PolicyRule | None = None
    script: ScriptRule | None = None
    effective_at: datetime
    expires_at: datetime | None = None

    @model_validator(mode='after')
    def dates(self):
        if self.rich_body is not None and '\n'.join(b.text for b in self.rich_body)!=self.body:raise ValueError('rich_body_text_mismatch')
        if not self.body.strip():raise ValueError('knowledge_body_blank')
        if self.effective_at.tzinfo is None or (self.expires_at and self.expires_at.tzinfo is None):
            raise ValueError('timezone_required')
        if self.expires_at and self.expires_at <= self.effective_at:
            raise ValueError('invalid_date_range')
        return self

class Login(DTO):
    password: str = Field(min_length=1,max_length=256)
    username: Identifier = 'administrator'

class AccountCreate(DTO):
    username: Identifier
    password: str = Field(min_length=12,max_length=256)
    role: Literal['admin','supervisor','agent'] = 'agent'

class ShopUpdate(DTO):
    name: ShortText
    logo: str = Field(default='',max_length=500,pattern=r'^(?:|/assets/[A-Za-z0-9._/-]+)$')
    service_hours: str = Field(default='',max_length=200)
    timezone: Literal['Asia/Shanghai'] = 'Asia/Shanghai'
    default_greeting: str = Field(default='你好，请选择商品并描述问题。',max_length=500)

class IngestRow(DTO):
    row_no: int = Field(ge=1)
    knowledge_id: Identifier | None = None
    expected_version: int | None = Field(default=None,ge=1)
    data: dict

class IngestRequest(DTO):
    batch_id: Identifier
    rows: list[IngestRow] = Field(min_length=1,max_length=1000)
    @model_validator(mode='after')
    def unique_rows(self):
        if len({r.row_no for r in self.rows})!=len(self.rows):raise ValueError('duplicate_row_number')
        ids=[r.knowledge_id for r in self.rows if r.knowledge_id]
        if len(set(ids))!=len(ids):raise ValueError('duplicate_knowledge_id')
        return self

class Feedback(DTO):
    message_id: Identifier
    helpful: bool
    reason: str = Field(default='',max_length=500)

class AdminTest(DTO):
    conversation_id: Identifier
    question: Question

class ReviewRequest(DTO):
    item_ids: list[Identifier] = Field(default_factory=list)
    reason: ShortText

class HumanReply(DTO):
    text: str = Field(min_length=1,max_length=4000)
    citation_ids: list[Identifier] = Field(default_factory=list,max_length=5)

class WorkbenchMetadata(DTO):
    tags: list[ShortText] = Field(default_factory=list,max_length=12)
    note: str = Field(default='',max_length=3000)
    problem_key: str = Field(default='',max_length=300)

class EndConversation(DTO):
    reason: Literal['resolved','unresolved','invalid','other']

class NoticePreferences(DTO):
    enabled: bool = True
    sound: bool = False
    backlog_threshold: int = Field(default=5,ge=1,le=100)
    phrases: list[ShortText] = Field(default_factory=list,max_length=20)

class QCEntry(DTO):
    message_id: Identifier
    item_id: Identifier
    kind: Literal['policy','image','size','general']
    action: Literal['exchange','return_goods'] | None = None
    image_id: Identifier | None = None
    expected: Literal['eligible','ineligible','need_info','human_review'] | None = None
    expected_findings: list[Literal['damage','stain','no_clear_defect','unknown']] = Field(default_factory=list,max_length=2)
    accepted: bool | None = None
    score: int = Field(default=3,ge=1,le=5)
    issue: Literal['none','inaccurate_answer','knowledge_gap','vision_error'] = 'none'
    note: str = Field(default='',max_length=2000)

class ImportConfirm(DTO):
    row_numbers: list[int] = Field(min_length=1,max_length=1000)

class ErrorResponse(DTO):
    error: str
    detail: str

class Capability(DTO):
    state: Literal['not_implemented','not_configured','disabled','ready','error']
    reason: str

class Capabilities(DTO):
    text: Capability
    vision: Capability
    semantic_search: Capability

API_ROUTES = [
    ('GET','/api/products'),('GET','/api/products/{product_id}'),
    ('POST','/api/conversations'),('GET','/api/conversations/{conversation_id}'),
    ('PUT','/api/conversations/{conversation_id}/items'),
    ('POST','/api/conversations/{conversation_id}/questions'),
    ('GET','/api/conversations/{conversation_id}/requests/{request_id}'),
    ('POST','/api/conversations/{conversation_id}/end'),
    ('POST','/api/conversations/{conversation_id}/review'),
    ('POST','/api/conversations/{conversation_id}/feedback'),
    ('POST','/api/attachments'),('GET','/api/attachments/{attachment_id}'),
    ('PUT','/api/attachments/{attachment_id}/bindings'),
    ('GET','/api/capabilities'),('POST','/api/admin/login'),('POST','/api/admin/logout'),
    ('GET','/api/admin/session'),('GET','/api/admin/products'),
    ('POST','/api/admin/products'),('PUT','/api/admin/products/{product_id}'),
    ('GET','/api/admin/knowledge'),('POST','/api/admin/knowledge'),
    ('PUT','/api/admin/knowledge/{knowledge_id}'),
    ('POST','/api/admin/knowledge/{knowledge_id}/publish'),
    ('POST','/api/admin/knowledge/{knowledge_id}/disable'),
    ('GET','/api/admin/imports/template'),('POST','/api/admin/imports'),
    ('GET','/api/admin/imports/{import_id}'),
    ('POST','/api/admin/imports/{import_id}/confirm'),
    ('GET','/api/admin/imports/{import_id}/errors'),
    ('POST','/api/admin/tests'),('GET','/api/admin/conversations'),
    ('GET','/api/admin/conversations/{conversation_id}'),
    ('POST','/api/admin/conversations/{conversation_id}/{action}'),
    ('POST','/api/admin/cleanup'),
]
