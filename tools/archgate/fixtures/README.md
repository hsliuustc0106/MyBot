# archgate 夹具

每个子目录都是一棵微型仓库树，供测试把 `--root` 指向该目录。默认扫描真实仓库时会跳过本目录，因此负例夹具不会让空仓库上的 archgate 失败。

命名约定：`agXX_positive_*` 应通过全部 AG-01…AG-06；`agXX_negative_*` 至少应被对应规则拒绝。
