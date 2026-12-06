import os
from datetime import date, datetime, timezone
from uuid import UUID
from typing import Literal
import httpx
import psycopg
from psycopg.rows import dict_row
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/community")

async def user(authorization: str = Header(default="")):
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
    if not url or not key or not os.getenv("SUPABASE_DB_URL"):
        raise HTTPException(503, "커뮤니티 서버 설정을 확인해 주세요.")
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "인증이 필요해요.")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(url + "/auth/v1/user", headers={"apikey": key, "Authorization": authorization})
        if r.status_code != 200:
            raise HTTPException(401, "인증이 만료되었어요.")
        return UUID(r.json()["id"])
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(503, "인증 서버에 연결하지 못했어요.")

def db():
    return psycopg.connect(os.environ["SUPABASE_DB_URL"], row_factory=dict_row, connect_timeout=10)

def profile_required(c, uid):
    if not c.execute("select id from public.community_profiles where id=%s", (uid,)).fetchone():
        raise HTTPException(403, "프로필을 먼저 설정해 주세요.")

def owned(c, pid, uid):
    row = c.execute("select author_id from public.posts where id=%s for update", (pid,)).fetchone()
    if not row: raise HTTPException(404, "게시글이 없어요.")
    if row["author_id"] != uid: raise HTTPException(403, "작성자만 수정할 수 있어요.")

def photo_url(value, uid, bucket):
    prefix = os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1/object/public/" + bucket + "/" + str(uid) + "/"
    if value and (not value.startswith(prefix) or len(value) > 500 or "/" in value[len(prefix):] or not value[len(prefix):]):
        raise HTTPException(422, "이미지 주소가 올바르지 않아요.")
    return value

class ProfileIn(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    nickname: str = Field(min_length=1,max_length=30)
    birthday: date
    photo: str = Field(default="",max_length=500)

class PollIn(BaseModel):
    choices: list[str] = Field(min_length=2,max_length=10)
    multiple: bool

class PostIn(BaseModel):
    category: Literal["친구","연인"]
    title: str = Field(min_length=1,max_length=200)
    body: str = Field(max_length=10000)
    photos: list[str] = Field(default_factory=list,max_length=5)
    poll: PollIn | None = None

class CommentIn(BaseModel):
    text: str = Field(min_length=1,max_length=2000)
    parentId: UUID | None = None

class LikeIn(BaseModel):
    liked: bool

class VoteIn(BaseModel):
    choices: list[int] = Field(min_length=1,max_length=10)

@router.get("/profile")
def get_profile(uid=Depends(user)):
    with db() as c:
        row = c.execute("select p.name,p.birthday,cp.nickname,coalesce(cp.avatar_url,'') as photo from public.profiles p join public.community_profiles cp using(id) where p.id=%s",(uid,)).fetchone()
        return row

@router.post("/profile")
def save_profile(p: ProfileIn, uid=Depends(user)):
    if not p.name.strip() or not p.nickname.strip() or p.birthday > date.today():
        raise HTTPException(422,"프로필 정보를 확인해 주세요.")
    photo_url(p.photo,uid,"avatars")
    try:
        with db() as c:
            c.execute("insert into public.profiles(id,name,birthday) values(%s,%s,%s) on conflict(id) do update set name=excluded.name,birthday=excluded.birthday",(uid,p.name.strip(),p.birthday))
            c.execute("insert into public.community_profiles(id,nickname,avatar_url) values(%s,%s,%s) on conflict(id) do update set nickname=excluded.nickname,avatar_url=excluded.avatar_url",(uid,p.nickname.strip(),p.photo or None))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"이미 사용 중인 닉네임이에요.")
    return {"name":p.name.strip(),"nickname":p.nickname.strip(),"birthday":p.birthday,"photo":p.photo}

def stamp(d):
    return d.strftime("%m/%d %H:%M")

def feed(c, uid):
    rows=c.execute("select p.*,cp.nickname,cp.avatar_url from public.posts p join public.community_profiles cp on cp.id=p.author_id order by p.created_at desc limit 100").fetchall()
    out=[]
    for p in rows:
        pid=p["id"]
        likes=c.execute("select count(*) as n,coalesce(bool_or(user_id=%s),false) as liked from public.post_likes where post_id=%s",(uid,pid)).fetchone()
        comments=c.execute("select c.*,cp.nickname,cp.avatar_url from public.comments c join public.community_profiles cp on cp.id=c.author_id where post_id=%s order by c.created_at",(pid,)).fetchall()
        entries={x["id"]:{"id":str(x["id"]),"author":x["nickname"],"avatar":x["avatar_url"] or "", "date":stamp(x["created_at"]),"text":x["body"]} for x in comments}
        roots=[]
        for x in comments:
            if x["parent_id"] is None: roots.append(entries[x["id"]])
            elif x["parent_id"] in entries: entries[x["parent_id"]].setdefault("replies",[]).append(entries[x["id"]])
        poll=c.execute("select * from public.polls where post_id=%s",(pid,)).fetchone()
        obj=None
        if poll:
            opts=c.execute("select o.label,o.position,count(v.user_id) as n,coalesce(bool_or(v.user_id=%s),false) as voted from public.poll_options o left join public.poll_votes v on v.option_id=o.id where o.poll_id=%s group by o.id order by o.position",(uid,poll["id"])).fetchall()
            participants=c.execute("select count(distinct user_id) as n from public.poll_votes where poll_id=%s",(poll["id"],)).fetchone()["n"]
            obj={"choices":[o["label"] for o in opts],"multiple":poll["multiple"],"counts":[o["n"] for o in opts],"participants":participants,"voted":[i for i,o in enumerate(opts) if o["voted"]]}
        minutes=max(0,int((datetime.now(timezone.utc)-p["created_at"]).total_seconds()/60))
        age="방금" if minutes<1 else f"{minutes}분 전" if minutes<60 else f"{minutes//60}시간 전" if minutes<1440 else f"{minutes//1440}일 전"
        out.append({"id":str(pid),"own":p["author_id"]==uid,"category":p["category"],"title":p["title"],"body":p["body"],"photos":p["photos"],"author":p["nickname"],"avatar":p["avatar_url"] or "", "date":stamp(p["created_at"]),"age":age,"likes":likes["n"],"liked":likes["liked"],"hot":likes["n"]>=3,"comments":roots,"poll":obj})
    return out

@router.get("/posts")
def posts(uid=Depends(user)):
    with db() as c:
        profile_required(c,uid)
        return feed(c,uid)

def write_poll(c,pid,poll):
    old=c.execute("select * from public.polls where post_id=%s for update",(pid,)).fetchone()
    if old:
        labels=[r["label"] for r in c.execute("select label from public.poll_options where poll_id=%s order by position",(old["id"],)).fetchall()]
        if poll and labels==poll.choices and old["multiple"]==poll.multiple: return
        if c.execute("select 1 from public.poll_votes where poll_id=%s limit 1",(old["id"],)).fetchone():
            raise HTTPException(409,"투표가 시작된 선택지는 수정할 수 없어요.")
        c.execute("delete from public.polls where id=%s",(old["id"],))
    if poll:
        if any(not x.strip() or len(x)>200 for x in poll.choices) or len(set(x.strip() for x in poll.choices))!=len(poll.choices):
            raise HTTPException(422,"투표 선택지를 확인해 주세요.")
        ident=c.execute("insert into public.polls(post_id,multiple) values(%s,%s) returning id",(pid,poll.multiple)).fetchone()["id"]
        for i,label in enumerate(poll.choices):
            c.execute("insert into public.poll_options(poll_id,label,position) values(%s,%s,%s)",(ident,label,i))

def validate_post(p,uid):
    if not p.title.strip(): raise HTTPException(422,"제목을 입력해 주세요.")
    for photo in p.photos: photo_url(photo,uid,"community-images")

@router.post("/posts")
def create(p: PostIn, uid=Depends(user)):
    validate_post(p,uid)
    with db() as c:
        profile_required(c,uid)
        pid=c.execute("insert into public.posts(author_id,category,title,body,photos) values(%s,%s,%s,%s,%s) returning id",(uid,p.category,p.title.strip(),p.body.strip(),p.photos)).fetchone()["id"]
        write_poll(c,pid,p.poll)
        return {"id":str(pid)}

@router.post("/posts/{pid}/edit")
def edit(pid: UUID,p: PostIn,uid=Depends(user)):
    validate_post(p,uid)
    with db() as c:
        owned(c,pid,uid)
        c.execute("update public.posts set category=%s,title=%s,body=%s,photos=%s,updated_at=now() where id=%s",(p.category,p.title.strip(),p.body.strip(),p.photos,pid))
        write_poll(c,pid,p.poll)
    return {"ok":True}

@router.post("/posts/{pid}/delete")
def delete(pid: UUID,uid=Depends(user)):
    with db() as c:
        owned(c,pid,uid)
        c.execute("delete from public.posts where id=%s",(pid,))
    return {"ok":True}

@router.post("/posts/{pid}/like")
def like(pid: UUID,p: LikeIn,uid=Depends(user)):
    with db() as c:
        profile_required(c,uid)
        if not c.execute("select 1 from public.posts where id=%s",(pid,)).fetchone(): raise HTTPException(404,"게시글이 없어요.")
        if p.liked: c.execute("insert into public.post_likes(post_id,user_id) values(%s,%s) on conflict do nothing",(pid,uid))
        else: c.execute("delete from public.post_likes where post_id=%s and user_id=%s",(pid,uid))
    return {"ok":True}

@router.post("/posts/{pid}/comment")
def comment(pid: UUID,p: CommentIn,uid=Depends(user)):
    if not p.text.strip(): raise HTTPException(422,"댓글을 입력해 주세요.")
    with db() as c:
        profile_required(c,uid)
        if not c.execute("select 1 from public.posts where id=%s",(pid,)).fetchone(): raise HTTPException(404,"게시글이 없어요.")
        if p.parentId and not c.execute("select 1 from public.comments where id=%s and post_id=%s and parent_id is null",(p.parentId,pid)).fetchone():
            raise HTTPException(422,"댓글을 확인해 주세요.")
        c.execute("insert into public.comments(post_id,author_id,parent_id,body) values(%s,%s,%s,%s)",(pid,uid,p.parentId,p.text.strip()))
    return {"ok":True}

@router.post("/posts/{pid}/vote")
def vote(pid: UUID,p: VoteIn,uid=Depends(user)):
    with db() as c:
        profile_required(c,uid)
        poll=c.execute("select * from public.polls where post_id=%s for update",(pid,)).fetchone()
        if not poll: raise HTTPException(404,"투표가 없어요.")
        choices=set(p.choices)
        if len(choices)!=len(p.choices) or (not poll["multiple"] and len(choices)!=1): raise HTTPException(422,"선택지를 확인해 주세요.")
        if c.execute("select 1 from public.poll_votes where poll_id=%s and user_id=%s",(poll["id"],uid)).fetchone(): raise HTTPException(409,"이미 참여한 투표예요.")
        opts=c.execute("select id,position from public.poll_options where poll_id=%s",(poll["id"],)).fetchall()
        mapping={o["position"]:o["id"] for o in opts}
        if not choices.issubset(mapping): raise HTTPException(422,"선택지를 확인해 주세요.")
        for i in choices: c.execute("insert into public.poll_votes(poll_id,option_id,user_id) values(%s,%s,%s)",(poll["id"],mapping[i],uid))
    return {"ok":True}
