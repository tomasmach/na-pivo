/** Private favourite pubs ("srdcovky") on the server; see pubMarksClient. */

import {
  createPubMarksClient,
  type WirePubMark,
  type WirePubMarkRemoval,
} from './pubMarksClient';

const client = createPubMarksClient<'favorite'>({
  endpoint: '/v1/pub-favorites',
  listKey: 'favorites',
  submitSource: 'favorite_submit',
  fetchSource: 'favorites_fetch',
});

export const submitFavorite = client.submit;

export async function fetchFavorites(
  signal?: AbortSignal,
): Promise<{ favorites: WirePubMark[]; removed: WirePubMarkRemoval[] } | null> {
  const fetched = await client.fetchAll(signal);
  return fetched && { favorites: fetched.marks, removed: fetched.removed };
}
