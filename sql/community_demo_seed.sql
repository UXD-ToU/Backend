-- Demo-only records. Run once in Supabase SQL Editor as postgres.
-- No real user is modified. Demo identities have no credentials and are banned.
BEGIN;
INSERT INTO auth.users (id, aud, role, is_anonymous, banned_until, created_at, updated_at)
SELECT ('d3e00000-0000-4000-8000-' || lpad(i::text,12,'0'))::uuid,
       'authenticated','authenticated',true,'infinity'::timestamptz,now(),now()
FROM generate_series(1,4) AS g(i)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.profiles(id,name,birthday)
SELECT ('d3e00000-0000-4000-8000-' || lpad(i::text,12,'0'))::uuid,
       '시연용 계정 ' || i, DATE '2000-01-01'
FROM generate_series(1,4) AS g(i)
ON CONFLICT(id) DO NOTHING;

INSERT INTO public.community_profiles(id,nickname)
VALUES
('d3e00000-0000-4000-8000-000000000001','눈송이 (예시)'),
('d3e00000-0000-4000-8000-000000000002','종강송 (예시)'),
('d3e00000-0000-4000-8000-000000000003','선물친구 (예시)'),
('d3e00000-0000-4000-8000-000000000004','토유 (예시)')
ON CONFLICT(id) DO NOTHING;

INSERT INTO public.posts(id,author_id,category,title,body,created_at)
VALUES
('d3e10000-0000-4000-8000-000000000001','d3e00000-0000-4000-8000-000000000003','친구','친구가 학교쪽으로 놀러오는데',E'간단한 선물 추천해줄 수 있을까?\n먼데이피크닉은 닫았더라고...',now()-interval '1 minute'),
('d3e10000-0000-4000-8000-000000000002','d3e00000-0000-4000-8000-000000000004','연인','11월 말에 100일, 12월에 크리스마스인데 선물 고민이다....',E'나 20후반 애인 30초반인데...\n선물을 100일도 하고 크리스마스 선물도 해야 하나 아님 하나...',now()-interval '4 minutes'),
('d3e10000-0000-4000-8000-000000000003','d3e00000-0000-4000-8000-000000000001','친구','친구 생일선물 머가 좋을까',E'다 친구 위시리스트에 있는거야\n\n1. 리락쿠마 디카\n후보중 친구가 젤 좋아할 거 같은데 예약판매인데다\n출고일이 12월임 친구생일은 내일이고....\n\n2. 캘시퍼 조명\n내 기준이긴 한데 뭔가 실용성 없어보여서 꺼려짐...\n막상 별로일거 같아서.. 만약 이거 준다면 케이크도\n같이 줄 듯?',now()-interval '27 minutes'),
('d3e10000-0000-4000-8000-000000000004','d3e00000-0000-4000-8000-000000000004','연인','기념일에 직접 만든 선물 어때?','오래 간직할 수 있는 선물을 주고 싶어서 고민 중이야',now()-interval '1 hour')
ON CONFLICT(id) DO NOTHING;

INSERT INTO public.comments(id,post_id,author_id,body)
VALUES ('d3e20000-0000-4000-8000-000000000001','d3e10000-0000-4000-8000-000000000003','d3e00000-0000-4000-8000-000000000002','나도 리락쿠마 좋아해서 위시에 담아두고 생일 한 달 지나서 받았는데 너무!!!!! 좋앗어 ~~~~')
ON CONFLICT(id) DO NOTHING;

INSERT INTO public.polls(id,post_id,multiple)
VALUES ('d3e30000-0000-4000-8000-000000000001','d3e10000-0000-4000-8000-000000000003',false)
ON CONFLICT(post_id) DO NOTHING;

INSERT INTO public.poll_options(poll_id,label,position)
SELECT id, v.label,v.position FROM public.polls
CROSS JOIN (VALUES ('캘시퍼 조명',0),('리락쿠마 디카',1)) v(label,position)
WHERE post_id='d3e10000-0000-4000-8000-000000000003'
ON CONFLICT(poll_id,position) DO NOTHING;

-- 3+ likes is the existing HOT rule. Demo counts intentionally differ
-- from the design when necessary to place every sample in HOT.
INSERT INTO public.post_likes(post_id,user_id)
SELECT p.id,u.id FROM public.posts p
CROSS JOIN public.community_profiles u
WHERE p.id IN ('d3e10000-0000-4000-8000-000000000001','d3e10000-0000-4000-8000-000000000002','d3e10000-0000-4000-8000-000000000003','d3e10000-0000-4000-8000-000000000004')
AND u.id IN ('d3e00000-0000-4000-8000-000000000001','d3e00000-0000-4000-8000-000000000002','d3e00000-0000-4000-8000-000000000003','d3e00000-0000-4000-8000-000000000004')
ON CONFLICT DO NOTHING;
COMMIT;
