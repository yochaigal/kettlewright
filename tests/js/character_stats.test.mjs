import test from 'node:test';
import assert from 'node:assert/strict';

test('a sheet asks again only for changes to its own character', async () => {
  const { changesCharacter } = await import('../../app/static/src/js/character_stats.js');
  const sheet = { dataset: { characterId: '7' } };
  assert.equal(changesCharacter({ party_id: 1, characters: [7, 9] }, sheet), true);
  assert.equal(changesCharacter({ party_id: 1, characters: [9] }, sheet), false);
  assert.equal(changesCharacter({ party_id: 1, characters: [77] }, sheet), false);
  assert.equal(changesCharacter({ party_id: 1 }, sheet), true); // From a server before this.
  assert.equal(changesCharacter({ party_id: 1, characters: [9] }, { dataset: {} }), true); // A pet's sheet.
  assert.equal(changesCharacter({ party_id: 1, characters: [7] }, null), false);
});
