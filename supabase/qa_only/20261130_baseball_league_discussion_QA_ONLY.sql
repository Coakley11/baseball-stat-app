-- League Discussion Room storage. QA PROJECT ONLY (przcoiazzgsadiyrgrou) until the owner approves production.
-- DO NOT RUN AGAINST PRODUCTION (qhprdlwoxjpkiukxhftp).
--
-- One row per message (append-only; never a growing JSON blob), scoped by the canonical shared league id.
-- Same containment as baseball_shared_draft_rooms / baseball_shared_leagues: RLS on, no policies,
-- anon/authenticated revoked, service_role only. Membership and private visibility are enforced by
-- the app server (league_discussion.py) on every read and write, and private messages are filtered
-- in the query itself so a non-recipient's server request never receives them.

create table if not exists public.baseball_league_messages (
    seq bigserial primary key,
    league_id text not null,
    message_id text not null,
    client_message_id text not null,
    created_at timestamptz not null default now(),
    sender_id text not null,
    sender_name text not null default '',
    sender_team text not null default '',
    recipient_id text,                       -- null = public
    visibility text not null default 'public' check (visibility in ('public', 'private')),
    kind text not null default 'message' check (kind in ('message', 'announcement', 'rule')),  -- rule = rule-change event (JSON body)
    body text not null check (char_length(body) between 1 and 1000),
    reply_to text,
    deleted_at timestamptz,
    deleted_by text,
    constraint baseball_league_messages_private_has_recipient
        check (visibility = 'public' or recipient_id is not null),
    constraint baseball_league_messages_client_once unique (league_id, sender_id, client_message_id),
    constraint baseball_league_messages_id_unique unique (league_id, message_id)
);

create index if not exists baseball_league_messages_league_seq_idx
    on public.baseball_league_messages (league_id, seq);

create table if not exists public.baseball_league_presence (
    league_id text not null,
    member_id text not null,
    display_name text not null default '',
    team text not null default '',
    last_seen_at timestamptz not null default now(),
    primary key (league_id, member_id)
);

alter table public.baseball_league_messages enable row level security;
alter table public.baseball_league_presence enable row level security;
revoke all on public.baseball_league_messages from anon, authenticated;
revoke all on public.baseball_league_presence from anon, authenticated;
revoke all on sequence public.baseball_league_messages_seq_seq from anon, authenticated;
grant select, insert, update on public.baseball_league_messages to service_role;
grant select, insert, update, delete on public.baseball_league_presence to service_role;
grant usage, select on sequence public.baseball_league_messages_seq_seq to service_role;

-- Rollback (QA): drop table public.baseball_league_presence; drop table public.baseball_league_messages;
