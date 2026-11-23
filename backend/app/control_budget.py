"""Conservative per-UTC-day automatic-service admission. No secret data."""
from datetime import datetime,timezone,timedelta
import time

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .control_change import ControlChangeError
from .control_journal import MAX_HISTORY_BYTES,MAX_RECORDS

MAX_INSPECTIONS=40
MAX_VERSION_UNITS=1500
MAX_RESERVED_BYTES=40*MAX_HISTORY_BYTES
MAX_CHANGES=25


class ControlBudget:
    def __init__(self,database,*,clock=time.time):self.rows=database.control_network_budget;self.clock=clock

    def _reserve(self,increments,limits):
        now=datetime.fromtimestamp(self.clock(),timezone.utc);day=now.date().isoformat()
        self.rows.create_index('expires_at',expireAfterSeconds=0)
        query={'_id':day,'$and':[{'$or':[{name:{'$exists':False}},
                    {name:{'$lte':limit-increments[name]}}]} for name,limit in limits.items()]}
        try:
            result=self.rows.find_one_and_update(query,{'$inc':increments,'$setOnInsert':{
                'expires_at':datetime.combine(now.date()+timedelta(days=2),datetime.min.time(),timezone.utc)}},
                upsert=True,return_document=ReturnDocument.AFTER)
        except DuplicateKeyError:result=None
        if result is None:raise ControlChangeError('Automatic control service daily budget needs operator attention.')

    def inspection(self,versions):
        if type(versions) is not int or not 1<=versions<=MAX_RECORDS:
            raise ControlChangeError('Control inspection reservation rejected.')
        values={'inspections':1,'version_units':versions,'reserved_bytes':MAX_HISTORY_BYTES}
        self._reserve(values,{'inspections':MAX_INSPECTIONS,'version_units':MAX_VERSION_UNITS,'reserved_bytes':MAX_RESERVED_BYTES})

    def change(self):self._reserve({'changes':1},{'changes':MAX_CHANGES})

    def attention_required(self):
        day=datetime.fromtimestamp(self.clock(),timezone.utc).date().isoformat()
        row=self.rows.find_one({'_id':day})
        if row is None:return False
        if not isinstance(row,dict):raise ControlChangeError('Automatic control budget record rejected.')
        limits={'changes':MAX_CHANGES,'inspections':MAX_INSPECTIONS,'version_units':MAX_VERSION_UNITS,'reserved_bytes':MAX_RESERVED_BYTES}
        attention=False
        for name,limit in limits.items():
            value=row.get(name,0)
            if type(value) is not int or value<0:raise ControlChangeError('Automatic control budget counter rejected.')
            attention=attention or value>=limit
        return attention
