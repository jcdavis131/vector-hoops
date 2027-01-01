/* cluster-ids.js — the cluster namespace registry. Read before joining.
 *
 * There are FOUR different K=8 clusterings of the same 12,966
 * player-seasons, and their bare integer ids collide: game14 index 3 is
 * not mtnn64 index 3 is not lite index 3 (Phase 0 audit: game14 vs
 * mtnn64 agree on 1,596/12,966 rows; the old lite `c` agreed with
 * game14 on only 6,117). Joining or labelling one namespace with
 * another's names is silently wrong for most rows.
 *
 * Namespaced ids (the only safe join keys):
 *   game14.k8.<0-7>     14-d stat k-means. vectors.json players[].c,
 *                       archetype_assignments gameCluster, and — since
 *                       pipeline/build_lite.py — every lite file's `c`
 *                       (they declare "clusterNamespace":"game14.k8").
 *   mtnn64.k8.<0-7>     64-d MTNN k-means. archetype_assignments
 *                       mtnnGlobal / mtnnGlobalName.
 *   eraNative.<era>.<slug>  era-native MTNN clusters, name-keyed.
 *   lite.k8.<0-7>       RETIRED: the pre-rebuild lite clustering. Its
 *                       names are unknown; never borrow game14 names
 *                       for it. No shipped file carries it any more.
 *   mtnnHead.k8.<0-7>   MTNN archetype-head logits (mtnn_arch.json
 *                       gameArchetypes): trained against the PREVIOUS
 *                       game clustering, so its labels are legacy —
 *                       do not rename them with current game14 names.
 *
 * Names below are the Phase 0 clusters_manifest names, identical to
 * vectors.json["clusters"] (game14) and the assignments' mtnnGlobalName
 * set (mtnn64); tests/test_cluster_namespaces.py locks that equality.
 */
(function (global) {
  'use strict';
  var NAMES = {
    'game14.k8': [
      'Rim Protection + Offensive Glass',
      'Three-Point Volume (Low Finishing)',
      'Playmaking + Steals',
      'Offensive Glass + Defensive Glass',
      'Three-Point Volume + Shot Volume',
      'Three-Point Volume + Three-Point Accuracy',
      'Scoring Volume + Shot Volume',
      'Rim Pressure (FTs) + Defensive Glass'
    ],
    'mtnn64.k8': [
      'Perimeter Shooting + Free-Throw Shooting',
      'Interior Finishing + Defensive Glass',
      'Playmaking + Ball Pressure',
      'Scoring Volume + Free-Throw Shooting',
      'Offensive Glass + Rim Protection',
      'Scoring Volume + Perimeter Shooting',
      'Offensive Glass + Rim Protection + Scoring Efficiency',
      'Offensive Glass + Rim Protection + Ball Pressure'
    ]
  };
  function id(namespace, index) {
    if (!NAMES[namespace] || !(index >= 0 && index < NAMES[namespace].length)) return null;
    return namespace + '.' + index;
  }
  function name(clusterId) {
    var m = /^(game14\.k8|mtnn64\.k8)\.(\d+)$/.exec(clusterId || '');
    return m ? NAMES[m[1]][Number(m[2])] : null;
  }
  global.VHClusterIds = { NAMES: NAMES, id: id, name: name };
  if (typeof module !== 'undefined' && module.exports) module.exports = global.VHClusterIds;
})(typeof window !== 'undefined' ? window : globalThis);
