"""The Domluva of a ping or plan: one conversation shared by everyone invited.

Whoever can see the activity reads it, even when they are not friends with each
other, because the host invited them to the same table. Messages between blocked
accounts are hidden both ways. An ended activity can still be read until the prune
job deletes it, so a late tap on a notification shows how the talk ended.
"""

from __future__ import annotations

from datetime import datetime

from django.db import transaction
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.utils import timezone as dj_timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from pubs.api.throttling import SharedScopedRateThrottle as ScopedRateThrottle
from pubs.i18n import LocalizedText
from pubs.models import (
    Account,
    FriendActivityChatState,
    FriendActivityMessage,
    FriendActivityResponse,
    FriendPubActivity,
)

from .authentication import AccountTokenAuthentication
from .serializers import (
    FriendActivityChatPatchSerializer,
    FriendActivityMessageRequestSerializer,
    FriendProfileSerializer,
)
from .ugc_consent import ugc_consent_precondition
from .views import (
    _accepted_friend_ids,
    _apply_friend_activity_visibility,
    _blocked_account_ids,
    _dispatch_friend_push,
    _friend_display_name,
    _friend_profile_context,
)

MESSAGES_LIMIT = 200

Answer = FriendActivityResponse.Response


def chat_summaries(viewer: Account) -> dict[int, dict]:
    """Last message and unread count per open activity the viewer can see, by activity pk.

    Activities without a visible message are left out. Cached on the request's
    account, because every card and badge of one answer reads the same numbers.
    """

    cached = getattr(viewer, "_chat_summaries_cache", None)
    if cached is not None:
        return cached
    now = dj_timezone.now()
    blocked = _blocked_account_ids(viewer)
    friend_ids = [fid for fid in _accepted_friend_ids(viewer) if fid not in blocked]
    open_rows = FriendPubActivity.objects.filter(active=True, expires_at__gt=now)
    theirs = _apply_friend_activity_visibility(
        open_rows.filter(
            account_id__in=friend_ids, account__status=Account.Status.ACTIVE, account__ghost_mode=False
        ),
        viewer,
    )
    states = FriendActivityChatState.objects.filter(activity_id=OuterRef("activity_id"), account=viewer)
    rows = list(
        FriendActivityMessage.objects.filter(is_removed=False, account__status=Account.Status.ACTIVE)
        .filter(Q(activity__in=open_rows.filter(account=viewer).values("pk")) | Q(activity__in=theirs.values("pk")))
        .exclude(account_id__in=blocked)
        .annotate(seen_at=Subquery(states.values("read_at")[:1]))
        .order_by()
        .values("activity_id", "seen_at")
        .annotate(
            count=Count("pk"),
            last_pk=Max("pk"),
            unread=Count(
                "pk",
                filter=~Q(account=viewer) & (Q(seen_at__isnull=True) | Q(created_at__gt=F("seen_at"))),
            ),
        )
    )
    summaries: dict[int, dict] = {}
    if rows:
        ids = [row["activity_id"] for row in rows]
        last = FriendActivityMessage.objects.select_related("account").in_bulk([row["last_pk"] for row in rows])
        muted = set(
            FriendActivityChatState.objects.filter(
                activity_id__in=ids, account=viewer, muted=True
            ).values_list("activity_id", flat=True)
        )
        summaries = {
            row["activity_id"]: {
                "count": row["count"],
                "unread": row["unread"],
                "last": last[row["last_pk"]],
                "muted": row["activity_id"] in muted,
            }
            for row in rows
            if row["last_pk"] in last
        }
    viewer._chat_summaries_cache = summaries
    return summaries


def forget_chat_summaries(viewer: Account) -> None:
    viewer._chat_summaries_cache = None


def unread_message_count(viewer: Account) -> int:
    """What the Parta tab adds to its number: muted talks and those I turned down stay out."""

    unread = {
        pk: row["unread"] for pk, row in chat_summaries(viewer).items() if row["unread"] and not row["muted"]
    }
    if not unread:
        return 0
    declined = set(
        FriendActivityResponse.objects.filter(
            account=viewer, activity_id__in=unread, response=Answer.CANT
        ).values_list("activity_id", flat=True)
    )
    return sum(count for pk, count in unread.items() if pk not in declined)


def add_message(activity: FriendPubActivity, author: Account, client_id, body: str) -> tuple[FriendActivityMessage, bool]:
    message, created = FriendActivityMessage.objects.get_or_create(
        account=author, client_id=client_id, defaults={"activity": activity, "body": body}
    )
    forget_chat_summaries(author)
    return message, created


def message_followers(activity: FriendPubActivity, author: Account) -> list[int]:
    """Who hears about a new message: the host, whoever goes or might, and silent ones who joined the talk."""

    from .parta_views import _invitee_ids

    answers = dict(
        FriendActivityResponse.objects.filter(activity=activity).values_list("account_id", "response")
    )
    writers = set(
        FriendActivityMessage.objects.filter(activity=activity, is_removed=False).values_list(
            "account_id", flat=True
        )
    )
    muted = set(
        FriendActivityChatState.objects.filter(activity=activity, muted=True).values_list(
            "account_id", flat=True
        )
    )
    quiet = muted | _blocked_account_ids(author) | {author.pk}
    followers = [
        fid
        for fid in _invitee_ids(activity)
        if answers.get(fid) in (Answer.GOING, Answer.MAYBE) or (fid not in answers and fid in writers)
    ]
    return [fid for fid in (activity.account_id, *followers) if fid not in quiet]


def push_message(activity: FriendPubActivity, author: Account, body: str, recipient_ids: list[int]) -> None:
    if not recipient_ids:
        return
    _dispatch_friend_push(
        recipient_ids,
        LocalizedText("%(name)s, %(place)s", {"name": _friend_display_name(author), "place": activity.name}),
        body,
        chat_push_data(activity),
    )


def chat_push_data(activity: FriendPubActivity) -> dict:
    # Released apps open the plan for friend_plan; newer ones open the Domluva for `chat`.
    return {
        "kind": "friend_plan",
        "activity_id": str(activity.public_id),
        "pub_cache_key": activity.cache_key,
        "chat": True,
    }


def ghost_error() -> Response:
    return Response(
        {"detail": gettext("Jsi neviditelný. Zviditelni se, ať parta ví, kdo píše."), "code": "ghost_mode"},
        status=status.HTTP_400_BAD_REQUEST,
    )


def _gone() -> Response:
    return Response(
        {"detail": gettext("Domluva už skončila."), "code": "chat_ended"},
        status=status.HTTP_404_NOT_FOUND,
    )


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _message_payload(message: FriendActivityMessage, viewer: Account, context: dict) -> dict:
    return {
        "id": str(message.public_id),
        "client_id": str(message.client_id) if message.account_id == viewer.pk else None,
        "account": FriendProfileSerializer(message.account, context=context).data,
        "is_mine": message.account_id == viewer.pk,
        "body": message.body,
        "created_at": _iso(message.created_at),
    }


class PartaChatView(APIView):
    """GET / POST / PATCH /v1/friends/pub-activity/<id>/messages.

    GET returns the newest messages with who said they are coming, POST writes one
    (idempotent per ``client_id``), PATCH moves my read mark or mutes the talk.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get_throttles(self):
        self.throttle_scope = "activity_messages" if self.request.method == "POST" else "friends_dashboard"
        return super().get_throttles()

    def _load(self, request: Request, activity_id) -> FriendPubActivity | None:
        from .parta_views import _can_see

        activity = FriendPubActivity.objects.select_related("account").filter(public_id=activity_id).first()
        return activity if activity is not None and _can_see(activity, request.user) else None

    def get(self, request: Request, activity_id) -> Response:
        from .parta_views import _is_open, _visible_person

        activity = self._load(request, activity_id)
        if activity is None:
            return _gone()
        viewer = request.user
        context = _friend_profile_context(request)
        messages = list(
            FriendActivityMessage.objects.filter(
                activity=activity, is_removed=False, account__status=Account.Status.ACTIVE
            )
            .exclude(account_id__in=_blocked_account_ids(viewer))
            .select_related("account")
            .order_by("-created_at", "-pk")[:MESSAGES_LIMIT]
        )[::-1]
        answers = list(
            FriendActivityResponse.objects.filter(activity=activity)
            .select_related("account")
            .order_by("updated_at", "pk")
        )
        state = FriendActivityChatState.objects.filter(activity=activity, account=viewer).first()
        now = dj_timezone.now()
        return Response(
            {
                "open": _is_open(activity, now),
                "ended_by_host": not activity.active and activity.expires_at > now,
                "name": activity.name,
                "host": FriendProfileSerializer(activity.account, context=context).data,
                "is_mine": activity.account_id == viewer.pk,
                "my_response": next((row.response for row in answers if row.account_id == viewer.pk), None),
                "muted": state.muted if state else False,
                "read_at": _iso(state.read_at) if state and state.read_at else None,
                "messages": [_message_payload(row, viewer, context) for row in messages],
                "going": [
                    {
                        "account": FriendProfileSerializer(row.account, context=context).data,
                        "is_mine": row.account_id == viewer.pk,
                        "at": _iso(row.updated_at),
                    }
                    for row in answers
                    if row.response == Answer.GOING
                    and (row.account_id == viewer.pk or _visible_person(row.account, viewer))
                ],
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request: Request, activity_id) -> Response:
        from .parta_views import _is_open

        serializer = FriendActivityMessageRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        activity = self._load(request, activity_id)
        if activity is None:
            return _gone()
        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition
        if request.user.ghost_mode:
            return ghost_error()
        data = serializer.validated_data
        with transaction.atomic():
            locked = FriendPubActivity.objects.select_for_update().get(pk=activity.pk)
            if not _is_open(locked, dj_timezone.now()):
                return _gone()
            message, created = add_message(activity, request.user, data["client_id"], data["body"])
        if message.activity_id != activity.pk or message.is_removed:
            return Response(
                {"detail": gettext("Zpráva už tu není."), "code": "message_removed"},
                status=status.HTTP_409_CONFLICT,
            )
        if created:
            push_message(activity, request.user, message.body, message_followers(activity, request.user))
        return Response(
            {"message": _message_payload(message, request.user, _friend_profile_context(request))},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def patch(self, request: Request, activity_id) -> Response:
        serializer = FriendActivityChatPatchSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        activity = self._load(request, activity_id)
        if activity is None:
            return _gone()
        data = serializer.validated_data
        read_at = None
        if "read_message_id" in data:
            read_at = (
                FriendActivityMessage.objects.filter(activity=activity, public_id=data["read_message_id"])
                .values_list("created_at", flat=True)
                .first()
            )
        with transaction.atomic():
            state, _ = FriendActivityChatState.objects.select_for_update().get_or_create(
                activity=activity, account=request.user
            )
            # Two phones can report out of order; the mark never moves back.
            if read_at is not None and (state.read_at is None or read_at > state.read_at):
                state.read_at = read_at
            if "muted" in data:
                state.muted = data["muted"]
            state.save(update_fields=["read_at", "muted"])
        forget_chat_summaries(request.user)
        return Response(
            {"muted": state.muted, "unread_messages": unread_message_count(request.user)},
            status=status.HTTP_200_OK,
        )


class PartaChatMessageView(APIView):
    """DELETE /v1/friends/messages/<id> — take back my own message."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def delete(self, request: Request, message_id) -> Response:
        removed = FriendActivityMessage.objects.filter(
            public_id=message_id, account=request.user, is_removed=False
        ).update(is_removed=True)
        return Response({"removed": removed > 0}, status=status.HTTP_200_OK)


ANSWER_TITLES = {
    Answer.GOING: gettext_lazy("%(name)s už jde za tebou"),
    Answer.MAYBE: gettext_lazy("%(name)s možná dorazí"),
    Answer.CANT: gettext_lazy("%(name)s nedorazí"),
}
