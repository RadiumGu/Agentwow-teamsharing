"""外交官的 A2A 服务（AgentCore Runtime，A2A 0.3，端口 9000）。规则都在 core.py，这里只接协议和 S3。

身份：AgentCore 先用 SigV4 + resource policy 拦住别人，能进来的只有 DIP_PARTNER 那一队的角色。
环境变量：DIP_ME、DIP_PARTNER、DIP_BUCKET（必填）；DIP_HOST 默认 127.0.0.1，部署模板里设成容器内地址。
"""
import asyncio
import json
import os
import time

import boto3
from botocore.exceptions import ClientError

import core

from a2a.server.agent_execution import AgentExecutor
from a2a.types import AgentCapabilities, AgentCard, AgentSkill, DataPart, Part
from a2a.utils import new_agent_parts_message
from bedrock_agentcore.runtime import serve_a2a


class S3Store:
    def __init__(self, bucket, partner):
        self.s3, self.b, self.p = boto3.client("s3"), bucket, f"in/{partner}/"

    def about(self):
        try:
            return json.loads(self.s3.get_object(Bucket=self.b, Key="out/about.json")["Body"].read())
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "AccessDenied"):       # 没有 List 权限时，不存在也报 AccessDenied
                return {}
            raise

    def count(self):
        return self.s3.list_objects_v2(Bucket=self.b, Prefix=self.p, MaxKeys=core.INBOX_MAX)["KeyCount"]

    def put(self, id_, row):
        try:
            self.s3.put_object(Bucket=self.b, Key=f"{self.p}{id_}.json", Body=core.dumps(row).encode(), ContentType="application/json", IfNoneMatch="*")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "PreconditionFailed":
                return False
            raise


class Diplomat(AgentExecutor):
    def __init__(self, me, partner, store):
        self.me, self.partner, self.store = me, partner, store

    async def execute(self, context, event_queue):
        data = [p.root.data for p in (context.message.parts if context.message else []) if isinstance(p.root, DataPart)]
        r = await asyncio.to_thread(core.handle, data[0] if len(data) == 1 else None, self.me, self.partner, self.store, time.time())
        print(core.dumps({"from": self.partner, "ok": r["ok"], "id": r.get("id"), "status": r.get("status"), "error": r.get("error")}), flush=True)
        await event_queue.enqueue_event(new_agent_parts_message([Part(root=DataPart(data=r))], context.context_id, context.task_id))

    async def cancel(self, context, event_queue):
        raise NotImplementedError("nothing to cancel: every request is answered at once")


def card(me):
    j = ["application/json"]
    skill = [AgentSkill(id=k, name=k, description=d, tags=["wow", "raid"]) for k, d in (
        ("about", "What this team shares: line-up, free times, what it wants to fight."),
        ("message", "Leave a text message for this team."),
        ("propose", "Propose a joint raid: boss, start time, teams, leader, plan id."),
        ("answer", "Accept, decline or counter an earlier proposal."))]
    return AgentCard(name=f"{me} diplomat", description=f"Deterministic mailbox agent of team {me}. {core.USAGE}", version="1.0.0", url="http://localhost:9000/",
                     capabilities=AgentCapabilities(streaming=False), default_input_modes=j, default_output_modes=j, skills=skill)


if __name__ == "__main__":
    me, partner = os.environ["DIP_ME"], os.environ["DIP_PARTNER"]
    serve_a2a(Diplomat(me, partner, S3Store(os.environ["DIP_BUCKET"], partner)), card(me), host=os.environ.get("DIP_HOST", "127.0.0.1"))
