"""gfx_vk_quirks.c's fence_ring row and gfx_vk_core.c timeline_wanted: submissions signal fences on Turnip, whose emulated timeline semaphore makes each
vkQueueSubmit wait for the submissions before it, and the timeline semaphore on every other driver; DM_VK_QUIRK_FENCE_RING and DM_VK_X_FENCES force either."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

import sys; sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / 'nxnative/dm/android'
STUB = r'''
#pragma once
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <stdlib.h>
#include <string.h>
#define VKLOG(...) ((void)0)
extern VkDriverId t_id; extern const char *t_name;
static inline VkResult vkEnumerateDeviceExtensionProperties(VkPhysicalDevice d, const char *l, uint32_t *n, VkExtensionProperties *e) { (void)d; (void)l; (void)e; *n = 0; return VK_SUCCESS; }
static inline void vkGetPhysicalDeviceProperties2(VkPhysicalDevice d, VkPhysicalDeviceProperties2 *p) {
    (void)d; VkPhysicalDeviceDriverProperties *dp = p->pNext; dp->driverID = t_id; strcpy(dp->driverName, t_name); }
#include "gfx_vk_quirks.h"
'''
MAIN = r'''
#include "gfx_vk.h"
#include <stdio.h>
VkDriverId t_id; const char *t_name = "";
@WANTED@
int main(int argc, char **argv) {   // driver id, vendor, driver name, device name
    (void)argc; VkPhysicalDeviceProperties p = {.apiVersion = VK_API_VERSION_1_3, .vendorID = (uint32_t)strtoul(argv[2], 0, 0)};
    t_id = (VkDriverId)atoi(argv[1]); t_name = argv[3]; strcpy(p.deviceName, argv[4]);
    vk_quirks_init(0, &p); printf("%d", timeline_wanted()); return 0;
}
'''
QUALCOMM, TURNIP, MALI, XCLIPSE, POWERVR = 8, 18, 9, 21, 7   # VkDriverId
DRIVERS = {'qualcomm': (QUALCOMM, 0x5143, 'Qualcomm Technologies Inc. Adreno Vulkan Driver', 'Adreno (TM) 830'), 'mali': (MALI, 0x13B5, 'Mali-G715', 'Mali-G715'),
           'xclipse': (XCLIPSE, 0x144D, 'Samsung', 'Samsung Xclipse 940'), 'powervr': (POWERVR, 0x1010, 'PowerVR', 'PowerVR D-Series'),
           'turnip': (TURNIP, 0x5143, 'turnip Mesa driver', 'Adreno (TM) 830'), 'turnip by its name': (0, 0x5143, 'turnip Mesa driver', 'Adreno (TM) 740'),
           'turnip by the device': (0, 0x5143, '', 'Turnip Adreno (TM) 740')}


@unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
class FenceRing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='nx2a-fence-ring-'); cls.addClassCleanup(cls.tmp.cleanup)
        d = Path(cls.tmp.name); shutil.copy(ANDROID / 'gfx_vk_quirks.c', d); shutil.copy(ANDROID / 'gfx_vk_quirks.h', d)
        core = csrc.read('nxnative/dm/android/gfx_vk_core.c')
        at = core.index('static int timeline_wanted(')
        (d / 'gfx_vk.h').write_text(STUB, encoding='utf-8')
        (d / 'main.c').write_text(MAIN.replace('@WANTED@', core[at:core.index('\n', at)]), encoding='utf-8')
        cls.binary = d / ('t.exe' if os.name == 'nt' else 't')
        subprocess.run(['cc', '-std=gnu11', '-O1', '-I', str(d), '-I', str(ROOT / 'nxnative/dm/third_party/vulkan-headers/include'), str(d / 'main.c'), str(d / 'gfx_vk_quirks.c'), '-o', str(cls.binary)],
                       check=True, capture_output=True, text=True)

    def wanted(self, driver, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith('DM_VK_')}; e.update(env)
        return subprocess.run([str(self.binary), *map(str, DRIVERS[driver])], env=e, check=True, capture_output=True, text=True).stdout == '1'

    def test_only_turnip_takes_the_ring(self):
        self.assertEqual({k: self.wanted(k) for k in DRIVERS}, {k: not k.startswith('turnip') for k in DRIVERS})

    def test_switches(self):
        self.assertTrue(self.wanted('turnip', DM_VK_QUIRK_FENCE_RING='0'))
        self.assertFalse(self.wanted('qualcomm', DM_VK_QUIRK_FENCE_RING='1'))
        self.assertFalse(self.wanted('qualcomm', DM_VK_X_FENCES='1'))
        self.assertFalse(self.wanted('turnip', DM_VK_QUIRK_FENCE_RING='0', DM_VK_X_FENCES='1'))   # a profile's switch stays

    def test_core_asks(self):   # the device's feature is used only where timeline_wanted says so
        self.assertIn('V.has_timeline = has && timeline_wanted();', csrc.read('nxnative/dm/android/gfx_vk_core.c'))


if __name__ == '__main__':
    unittest.main()
