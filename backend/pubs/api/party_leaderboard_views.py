"""GET /v1/friends/leaderboard: the party board, me against my accepted friends.

Beers count exactly like the global board (only beers, no suspect rows, no red
days); pubs are the distinct places from visits and drinks, as on the global
board. A friend who hides their drinking from the party (switch off or ghost
mode), or whom the admins took off the boards, stays on the list without any
numbers: being in someone's party is not consent to be ranked by them.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from django.db.models import Count, F, Value
from django.db.models.functions import Coalesce, Concat
from django.utils import timezone as dj_timezone
from django.utils.translation import gettext
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from pubs.api.throttling import SharedScopedRateThrottle as ScopedRateThrottle
from pubs.mapper import maper_progress
from pubs.models import Account, DrinkLog, PubVisit

from .authentication import AccountTokenAuthentication
from .serializers import FriendProfileSerializer
from .views import (
    PRAGUE_TZ,
    _accepted_friend_ids,
    _blocked_account_ids,
    _friend_profile_context,
    _leaderboard_countable_beer_drinks,
)


class PartyLeaderboardQuerySerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=["beers", "pubs", "mapper"], required=False, default="beers")
    period = serializers.ChoiceField(choices=["week", "year", "all"], required=False, default="week")


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=PRAGUE_TZ)


def party_period_bounds(period: str, now: datetime) -> tuple[datetime | None, datetime | None, datetime | None]:
    """(start, end, previous start) in Prague time; all None for the all-time board."""

    if period == "all":
        return None, None, None
    today = dj_timezone.localtime(now, PRAGUE_TZ).date()
    if period == "week":
        monday = today - timedelta(days=today.weekday())
        return (
            _local_midnight(monday),
            _local_midnight(monday + timedelta(days=7)),
            _local_midnight(monday - timedelta(days=7)),
        )
    return (
        _local_midnight(date(today.year, 1, 1)),
        _local_midnight(date(today.year + 1, 1, 1)),
        _local_midnight(date(today.year - 1, 1, 1)),
    )


def _beer_tallies(ids: list[int], start: datetime | None, end: datetime | None) -> dict[int, dict]:
    qs = _leaderboard_countable_beer_drinks(start, account_ids=ids)
    if end is not None:
        qs = qs.filter(drank_at__lt=end)
    evening = Concat(F("leaderboard_day_key"), Value("|"), Coalesce("cache_key", Value("")))
    rows = qs.values("account_id").annotate(beers=Count("id"), evenings=Count(evening, distinct=True)).order_by()
    return {row["account_id"]: {"beers": int(row["beers"]), "evenings": int(row["evenings"])} for row in rows}


def _pub_tallies(ids: list[int], start: datetime | None, end: datetime | None) -> Counter:
    visits = PubVisit.objects.filter(account_id__in=ids, cache_key__isnull=False).exclude(cache_key="")
    drinks = DrinkLog.objects.filter(account_id__in=ids, is_suspect=False, cache_key__isnull=False).exclude(
        cache_key=""
    )
    if start is not None:
        visits = visits.filter(started_at__gte=start)
        drinks = drinks.filter(drank_at__gte=start)
    if end is not None:
        visits = visits.filter(started_at__lt=end)
        drinks = drinks.filter(drank_at__lt=end)
    pairs = set(visits.order_by().values_list("account_id", "cache_key").distinct())
    pairs |= set(drinks.order_by().values_list("account_id", "cache_key").distinct())
    return Counter(account_id for account_id, _ in pairs)


def _previous_scores(category: str, ids: list[int], start: datetime, end: datetime) -> dict[int, int]:
    if category == "beers":
        tallies = _beer_tallies(ids, start, end)
        return {account_id: tally["beers"] for account_id, tally in tallies.items()}
    return dict(_pub_tallies(ids, start, end))


def _mapper_xp(account: Account) -> int:
    stats = getattr(account, "usage_stats", None)
    return int(getattr(stats, "mapper_xp", 0) or 0)


def _ranks(scores: dict[int, int]) -> dict[int, int]:
    """Equal scores share a place; nobody is ranked for nothing."""

    ranks: dict[int, int] = {}
    previous_score = None
    rank = 0
    for position, (account_id, score) in enumerate(
        sorted(((a, s) for a, s in scores.items() if s > 0), key=lambda item: -item[1]), start=1
    ):
        if score != previous_score:
            rank = position
            previous_score = score
        ranks[account_id] = rank
    return ranks


def _sort_name(account: Account) -> str:
    return (account.display_name or account.nickname or "").casefold()


class PartyLeaderboardView(APIView):
    """GET /v1/friends/leaderboard?category=beers|pubs|mapper&period=week|year|all"""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        query = PartyLeaderboardQuerySerializer(data=request.query_params)
        if not query.is_valid():
            return Response(
                {
                    "detail": gettext("Neplatné parametry žebříčku."),
                    "code": "invalid_params",
                    "errors": query.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        category = query.validated_data["category"]
        period = "all" if category == "mapper" else query.validated_data["period"]
        start, end, previous_start = party_period_bounds(period, dj_timezone.now())

        me = request.user
        blocked_ids = _blocked_account_ids(me)
        friend_ids = [friend_id for friend_id in _accepted_friend_ids(me) if friend_id not in blocked_ids]
        accounts = {
            account.id: account
            for account in Account.objects.filter(id__in=[me.id, *friend_ids], status=Account.Status.ACTIVE)
            .select_related("usage_stats")
        }
        accounts.setdefault(me.id, me)

        def counted(account: Account) -> bool:
            if account.id == me.id:
                return True
            return (
                account.share_drinks_with_parta
                and not account.ghost_mode
                and not account.excluded_from_leaderboards
            )

        counted_ids = [account_id for account_id, account in accounts.items() if counted(account)]
        beer_tallies = _beer_tallies(counted_ids, start, end) if category != "mapper" else {}
        pub_tallies = _pub_tallies(counted_ids, start, end) if category != "mapper" else Counter()
        if category == "beers":
            scores = {account_id: beer_tallies.get(account_id, {}).get("beers", 0) for account_id in counted_ids}
        elif category == "pubs":
            scores = {account_id: int(pub_tallies.get(account_id, 0)) for account_id in counted_ids}
        else:
            scores = {account_id: _mapper_xp(accounts[account_id]) for account_id in counted_ids}
        ranks = _ranks(scores)
        previous_ranks = (
            _ranks(_previous_scores(category, counted_ids, previous_start, start))
            if previous_start is not None
            else {}
        )

        context = _friend_profile_context(request)
        entries = []
        for account in accounts.values():
            is_counted = account.id in scores
            entry = {
                "account": FriendProfileSerializer(account, context=context).data,
                "is_me": account.id == me.id,
                "counted": is_counted,
                "rank": ranks.get(account.id),
                "previous_rank": previous_ranks.get(account.id),
                "score": scores.get(account.id),
                "beers": None,
                "evenings": None,
                "pubs": None,
                "mapper_level": None,
                "mapper_title": None,
            }
            if is_counted and category != "mapper":
                tally = beer_tallies.get(account.id, {})
                entry.update(
                    beers=tally.get("beers", 0),
                    evenings=tally.get("evenings", 0),
                    pubs=int(pub_tallies.get(account.id, 0)),
                )
            if is_counted and category == "mapper":
                progress = maper_progress(scores[account.id])
                entry.update(mapper_level=progress["level"], mapper_title=str(progress["title"]))
            entries.append((account, entry))

        entries.sort(
            key=lambda item: (
                not item[1]["counted"],
                item[1]["rank"] is None,
                item[1]["rank"] or 0,
                _sort_name(item[0]),
            )
        )
        return Response(
            {
                "category": category,
                "period": period,
                "period_start": start.isoformat() if start else None,
                "period_end": end.isoformat() if end else None,
                "compares_previous": previous_start is not None,
                "entries": [entry for _, entry in entries],
            },
            status=status.HTTP_200_OK,
        )
