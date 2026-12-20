# P4-PERSON-AVATAR-AFTER-FACE-WRITE-A

状态：IMPLEMENTED / VALIDATION PENDING；浏览器及真实图库由用户自行验收，未提交或推送。

单独人脸整理后通用刷新原先将 `/persons/{id}` 原始人物记录直接替换相册摘要；该记录不包含有效头像的缩略图地址，因而头像消失。现在通过既有 `/persons/{id}/photos?limit=1` 取得相册权威摘要，头像被移出时取当前有效头像、人物无照片时显示空状态；保留合并后的 canonical 人物、当前相册身份和 revision 守卫。读取失败提示返回人物列表重开；不修改写入、身份或事务。普通时间轴加载可能先于其异步结果返回，此处未验证最终可见结果。

性能：每次当前相册整理后使用一次既有摘要读取，最多返回一张照片；有效头像需要的已有成员筛选和排序仍可能随人物成员规模变化，未作延迟保证。无 schema/依赖或广泛公共改动，不触发全量回归。

验证：新增 `tests/unit/test_person_face_write_avatar_ui.py`，修复前 JUnit `test-results/person-face-write-avatar-before.xml` 复现失败，修复后覆盖头像替换/空状态、过期摘要、相册切换、合并和读取失败。最终 `test-results/person-face-write-avatar-final.xml`：53 passed，退出码 0；Ruff、Node 语法和 `git diff --check` 通过。命令：`$env:PYTHONPATH="$PWD;$PWD\src"; .venv\Scripts\python.exe -m pytest -q tests/unit/test_person_face_write_avatar_ui.py tests/unit/test_person_small_fixes_ui.py tests/unit/test_person_preview_navigation_ui.py tests/unit/test_person_loaded_pages_ui.py tests/unit/test_person_inbox_confirm_ui.py tests/integration/test_p4_person_albums.py --junitxml=test-results/person-face-write-avatar-final.xml --basetemp=.pytest-tmp/person-face-write-avatar-final`。

独立 Sol / low 复核：首次发现旧摘要导致照片刷新被跳过及错误提示入口不明确，已修复并增加合并、失败回归；同一独立 Sol / low 复看无阻断；普通时间轴异步完成和真实浏览器仍未验证。
