"""Shared video-console history filtering, independent of generation runtimes."""
import re
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4
from pydantic import BaseModel, Field
from fastapi import Query, HTTPException
from .jobs import utcnow


class HistoryFilters:
    def __init__(self, status: Literal['queued','running','succeeded','failed','cancelled']|None=None,
                 review: Literal['all','unreviewed','reviewed']='all',
                 quality_status: Literal['pending_review','accepted','rejected']|None=None,
                 created_after: datetime|None=None, created_before: datetime|None=None,
                 name_prefix: Annotated[str|None,Query(max_length=150)]=None,
                 sort: Literal['created_desc','created_asc']='created_desc'):
        self.status=status;self.review=review;self.quality_status=quality_status
        self.created_after=created_after;self.created_before=created_before
        self.name_prefix=name_prefix;self.sort=sort
        if any(d is not None and d.utcoffset() is None for d in (created_after,created_before)):
            raise HTTPException(422,detail='提交时间须包含时区')
        if created_after and created_before and created_after>created_before:
            raise HTTPException(422,detail='开始时间不能晚于结束时间')

    def query(self, kind):
        query={'type':kind,'deleted_at':None}
        if self.status:query['status']=self.status
        if self.quality_status=='pending_review':query['quality_status']={'$in':['pending_review',None]}
        elif self.quality_status:query['quality_status']=self.quality_status
        # Legacy accepted/rejected tasks may predate the reviewed_at field.
        reviewed={'$or':[{'reviewed_at':{'$ne':None}},{'quality_status':{'$in':['accepted','rejected']}}]}
        if self.review=='reviewed':query.update(reviewed)
        elif self.review=='unreviewed':query['$nor']=[reviewed]
        dates={}
        if self.created_after:dates['$gte']=self.created_after.astimezone(timezone.utc)
        if self.created_before:dates['$lte']=self.created_before.astimezone(timezone.utc)
        if dates:query['created_at']=dates
        if self.name_prefix:query['request.name']={'$regex':'^'+re.escape(self.name_prefix)}
        return query


def list_history(jobs,kind,filters,limit,offset,scope=None):
    query=filters.query(kind);query.update(scope or {})
    direction=1 if filters.sort=='created_asc' else -1
    cursor=jobs.collection.find(query).sort([('created_at',direction),('_id',direction)]).skip(offset).limit(limit)
    total=jobs.collection.count_documents(query)
    return {'items':[jobs.detail(r['_id']) for r in cursor], 'total':total,
            'limit':limit,'offset':offset,'has_more':offset+limit<total}


class BulkDeleteRequest(BaseModel):
    model_config={'extra':'forbid'}
    name_prefix: str=Field(min_length=1,max_length=150)
    job_ids: list[UUID]=Field(min_length=1,max_length=500)


def delete_history(jobs,kind,payload):
    """Hide only explicitly selected, terminal tasks with the matching literal prefix.

    Keep full task records and media for audit/recovery. Never cancel GPU work.
    """
    ids=list(dict.fromkeys(str(id) for id in payload.job_ids))
    query={'_id':{'$in':ids},'type':kind,'deleted_at':None,
           'request.name':{'$regex':'^'+re.escape(payload.name_prefix)},
           'status':{'$in':['succeeded','failed','cancelled']}}
    batch=str(uuid4())
    jobs.collection.update_many(query,{'$set':{'deleted_at':utcnow(),'deletion_batch_id':batch,
        'deletion_reason':'console_prefix_cleanup','deletion_name_prefix':payload.name_prefix}})
    deleted=[r['_id'] for r in jobs.collection.find({'deletion_batch_id':batch},{'_id':1})]
    return {'deleted_count':len(deleted),'deleted_ids':deleted,'skipped_count':len(ids)-len(deleted),'batch_id':batch}
