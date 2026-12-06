BEGIN;
REVOKE ALL ON public.profiles, public.community_profiles, public.posts, public.comments, public.post_likes, public.polls, public.poll_options, public.poll_votes FROM PUBLIC, anon, authenticated;
COMMIT;
