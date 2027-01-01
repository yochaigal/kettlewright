import test from 'node:test';
import assert from 'node:assert/strict';

test('a sheet asks again only for changes to its own character', async () => {
  const { changesCharacter } = await import('../../app/static/src/js/character_stats.js');
  const sheet = { dataset: { characterId: '7' } };
  assert.equal(changesCharacter({ party_id: 1, characters: [7, 9] }, sheet), true);
  assert.equal(changesCharacter({ party_id: 1, characters: [9] }, sheet), false);
  assert.equal(changesCharacter({ party_id: 1, characters: [77] }, sheet), false);
  assert.equal(changesCharacter({ party_id: 1 }, sheet), true); // From a server before this.
  const pet = { dataset: {} }; // What changes in it is told apart (party_actors_changed).
  assert.equal(changesCharacter({ party_id: 1, characters: [9], members: false }, pet), false);
  assert.equal(changesCharacter({ party_id: 1, characters: [9], members: true }, pet), true); // Whose is it now?
  assert.equal(changesCharacter({ party_id: 1, characters: [7] }, null), false);
});
