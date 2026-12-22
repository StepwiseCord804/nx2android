"""A registered texture ID or a dropped image makes the replay collect again only the sets that can use it (gfx_vk_tex.c vk_tex_kept), and a kept set or
cached view is always what a fresh lookup of its IDs gives. The production registry, change list, eviction, view cache, set memos and stage_set are compiled
unchanged around images that are plain records.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402
from test_vk_indirect_compute import production  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DM = ROOT / 'nxnative/dm'
TEX, EXEC = 'nxnative/dm/android/gfx_vk_tex.c', 'nxnative/dm/android/gfx_vk_exec.c'


@unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
class TextureChanges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='vk-tex-changes-')
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        header, state = production()[:2]
        (folder / 'runtime.h').write_text(header, encoding='utf-8')
        tex, replay = csrc.read(TEX), csrc.unit(EXEC)
        cuts = {
            'STATE': state,
            'IMAGES': csrc.between(tex, 'typedef struct { uint64_t pool; int64_t off; nvn_texdesc d; uint8_t family; } akey;', '// Each owning key remains unique', TEX),
            'CHANGES': 'enum { EVICT_KEEP = 60 }; static uint64_t g_img_evicted;\n' + csrc.between(tex, '// What the replay\'s caches of texture lookups', 'static void img_drop(', TEX),
            'EVICT': csrc.function(tex, 'static void evict_overlaps(', TEX),
            'REGISTRY': csrc.between(tex, 'enum { TREG_OLD = 3 };', '// Samplers as a bind saw them', TEX) +
                        'static pthread_mutex_t g_rmu = PTHREAD_MUTEX_INITIALIZER;\n' +
                        csrc.between(tex, 'void mtl_reg_tex(', 'static VkSamplerAddressMode wrap(', TEX),
            'DROP_POOL': csrc.function(tex, 'void vk_tex_drop_pool(', TEX),
            'VIEWS': csrc.between(replay, '// texture views by ID within a submission', '// Reuse within a submission', EXEC),
            'SETS': csrc.between(replay, 'enum { SETC = 8192', 'uint64_t g_c2_hit', EXEC),
            'MEMO': csrc.between(replay, 'enum { MEMO_CB = 16 };', '// ---------------- draws', EXEC),
        }
        code = (ROOT / 'tests/vk_tex_changes.c').read_text(encoding='utf-8')
        for marker, value in cuts.items():
            code = code.replace('/* ' + marker + ' */', value)
        (folder / 'check.c').write_text(code, encoding='utf-8')
        cls.exe = folder / 'check'
        subprocess.run(['cc', '-std=gnu11', '-fno-strict-aliasing', '-pthread', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unused-function',
                        '-Wno-unused-variable', '-Wno-missing-field-initializers', '-Wno-dangling-else', '-Wno-parentheses', '-Wno-format-truncation', '-Wno-misleading-indentation',
                        '-I' + str(folder), '-I' + str(DM / 'third_party/vulkan-headers/include'), '-I' + str(DM / 'gfx/nvn'), '-I' + str(DM / 'gfx/nvn/include'),
                        '-I' + str(DM / 'android'), str(folder / 'check.c'), '-o', str(cls.exe)], check=True)

    def run_case(self, case):
        r = subprocess.run([str(self.exe), case], timeout=60, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ids_a_set_does_not_use_leave_it(self):
        self.run_case('unrelated')

    def test_the_same_texture_again_is_no_change(self):
        self.run_case('same')

    def test_an_id_the_set_uses_is_looked_up_again(self):
        self.run_case('own')

    def test_evicted_and_finalized_images(self):
        self.run_case('evict')

    def test_random_streaming_matches_fresh_lookups(self):
        self.run_case('random')

    def test_list_read_while_registering(self):
        self.run_case('race')

    def test_stage_set_looks_ids_up_through_the_noting_wrapper(self):
        # an ID looked up without tex_dep would be missing from the memo's dep: a stale view nothing drops
        src = csrc.read('nxnative/dm/android/gfx_vk_exec_descriptors.inc')
        self.assertEqual([l for l in src.splitlines() if 'vk_tex_by_id(' in l.split('//')[0] and 'static vkimg_t *tex_by_id(' not in l], [])


if __name__ == '__main__':
    unittest.main()
