// Byte patterns from hoi4-bridge (MIT, 886a31af) src/bridge.cpp, checked against HOI4 1.20.2.1 hoi4.exe.
// loc_loader: ScanLoc; localize: ScanLocalize; tag_parse, country_by_id, tag_name, mem_file, writer_ctor: ScanData;
// box_insert, box_set, box_dtor, box_dtor_old: ScanEditBox (box_dtor is 1.19.4+, box_dtor_old earlier).
PATTERN(loc_loader, "E8 ?? ?? ?? ?? 48 89 5C 24 30 48 C7 44 24 28 00 00 00 00 C7 44 24 20 03 00 00 00 44 8B 4D ?? 48 8B 7D ?? 4C 8B C7 48 8B 5D ?? 48 8B D3 48 8B C8 E8 ?? ?? ?? ??")
PATTERN(localize, "48 89 6C 24 18 48 89 74 24 20 57 41 56 41 57 48 83 EC 50 45 33 FF 41 8B E9 44 38 3D ?? ?? ?? ?? 4D 8B F0 48 8B F2 48 8B F9 74 ??")
PATTERN(tag_parse, "48 8B 13 48 83 C2 20 48 8D 4D ?? E8 ?? ?? ?? ?? 8B 08 E9")
PATTERN(country_by_id, "48 8D 4D ?? E8 ?? ?? ?? ?? 48 8B C8 E8 ?? ?? ?? ?? 48 8B 88 D0 00 00 00 48 8B 71 18 BA A0 86 01 00")
PATTERN(tag_name, "40 53 48 83 EC 30 48 83 3D ?? ?? ?? ?? 00 48 8B D9 0F 84 ?? ?? ?? ?? 83 39 00 0F 84")
PATTERN(writer_ctor, "48 8D 05 ?? ?? ?? ?? C7 41 08 00 00 00 00 48 89 01 44 88 41 19 C6 41 1A 00 83 7A 10 00 48 89 51 10 0F 94 C0 88 41 18")
PATTERN(mem_file, "48 8B C8 E8 ?? ?? ?? ?? 48 8B D8 EB ?? 48 8B DF B9 58 00 00 00 E8 ?? ?? ?? ?? 48 89 84 24 ?? ?? ?? ?? 48 85 C0 74 ?? C6 44 24 20 01 41 B9 01 00 00 00 45 8B C1 48 8B D3 48 8B C8 E8 ?? ?? ?? ??")
PATTERN(box_insert, "48 89 74 24 18 57 48 83 EC 40 83 7A 10 01 48 8B F2 48 8B F9 75 ?? 48 8B 81 D8 00 00 00 48 85 C0 74 ?? 48 8B 52 18 48 8B CE 48 83 FA 03 76 ??")
PATTERN(box_set, "48 89 5C 24 10 57 48 83 EC 40 48 8B D9 0F 57 C0 0F 11 44 24 20 66 0F 6F 0D ?? ?? ?? ?? F3 0F 7F 4C 24 30 33 FF 89 7C 24 20 48 8D 4C 24 20")
PATTERN(box_dtor, "48 89 5C 24 08 48 89 74 24 10 57 48 83 EC 20 48 8B D9 48 8D 05 ?? ?? ?? ?? 48 89 01 48 8D 05 ?? ?? ?? ?? 48 89 81 80 00 00 00 48 8D 05 ?? ?? ?? ?? 48 89 81 A0 01 00 00")
PATTERN(box_dtor_old, "48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 20 8B EA 48 8B D9 48 8D 05 ?? ?? ?? ?? 48 89 01 48 8D 05 ?? ?? ?? ?? 48 89 81 80 00 00 00 48 8D 05 ?? ?? ?? ?? 48 89 81 A0 01 00 00")
PATTERN(itb_set_text, "48 89 5C 24 08 48 89 74 24 18 48 89 54 24 10 57 48 83 EC 20 48 8B F2 48 8B F9 48 81 C1 10 01 00 00 E8 ?? ?? ?? ?? 48 8D 97 10 01 00 00 48 8B 8F C8 00 00 00 E8 ?? ?? ?? ?? 48 8B CF E8 ?? ?? ?? ??")
PATTERN(itb_dtor, "40 53 48 83 EC 20 48 8B D9 48 8D 05 ?? ?? ?? ?? 48 89 01 44 0F B6 41 75 41 C0 E8 02 41 80 E0 01 48 8B 91 C8 00 00 00 48 8B 89 98 00 00 00 E8 ?? ?? ?? ??")
PATTERN(itb_del_dtor, "48 89 5C 24 08 57 48 83 EC 20 8B FA 48 8B D9 48 8D 05 ?? ?? ?? ?? 48 89 01 44 0F B6 41 75 41 C0 E8 02 41 80 E0 01 48 8B 91 C8 00 00 00 48 8B 89 98 00 00 00 E8 ?? ?? ?? ??")
