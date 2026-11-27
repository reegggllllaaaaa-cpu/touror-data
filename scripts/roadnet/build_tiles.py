#!/usr/bin/env python
"""用 pyvalhalla（3.9.3，與 App 內建 valhalla-mobile 同版）把 PBF 建成 valhalla_tiles.tar。
設定同 驗證/desk-1/scripts/build.sh：get_config 預設值，只改 tile_extract／tile_dir／admin／timezone／concurrency。
時區：pyvalhalla 不附 valhalla_build_timezones，用同資料夾的 valhalla_build_timezones（Valhalla 3.9.3 原版腳本，
需 spatialite-bin、unzip、curl）建 <工作目錄>/timezones.sqlite（放 tiles 資料夾外，不進 tar）。沒有時區庫，
建圖時節點沒有時區，時段管制（*:conditional）帶 date_time 也判斷不對；所以建不出來就中止。
已有建好的檔可用環境變數 TOUROR_TZ_SQLITE=<路徑> 直接沿用（本機測試用）。
用法：python -I build_tiles.py <in.pbf> <工作目錄>   → <工作目錄>/valhalla_tiles.tar"""
import json, os, shutil, subprocess, sys, time
import valhalla

def sh(cmd, log):
    print("$", " ".join(cmd), flush=True)
    with open(log, "w") as f:
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode:
        print(open(log).read()[-3000:]); sys.exit(f"失敗 {r.returncode}: {cmd[0]}")

def main():
    pbf, D = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    shutil.rmtree(D, ignore_errors=True); td = os.path.join(D, "valhalla_tiles"); os.makedirs(td)
    tar = os.path.join(D, "valhalla_tiles.tar"); open(tar, "w").close()
    c = valhalla.get_config(tile_extract=tar, tile_dir=td, verbose=False)
    c["mjolnir"]["admin"] = os.path.join(td, "admins.sqlite")
    c["mjolnir"]["timezone"] = tz = os.path.join(D, "timezones.sqlite")
    c["mjolnir"]["concurrency"] = 4
    cj = os.path.join(D, "valhalla.json"); json.dump(c, open(cj, "w"), indent=1)
    binp = subprocess.check_output([sys.executable, "-m", "valhalla", "print_bin_path"], text=True).strip()
    t = time.time()
    if os.environ.get("TOUROR_TZ_SQLITE"):
        shutil.copyfile(os.environ["TOUROR_TZ_SQLITE"], tz)
    else:
        with open(tz, "wb") as f, open(os.path.join(D, "valhalla_build_timezones.log"), "w") as lg:
            r = subprocess.run(["bash", os.path.join(os.path.dirname(os.path.abspath(__file__)), "valhalla_build_timezones")], stdout=f, stderr=lg)
        if r.returncode or os.path.getsize(tz) < 1_000_000:
            print(open(os.path.join(D, "valhalla_build_timezones.log")).read()[-3000:]); sys.exit("失敗：valhalla_build_timezones（需 spatialite-bin）")
    print("timezones.sqlite bytes", os.path.getsize(tz), f"{time.time()-t:.0f}s", flush=True)
    for name in ("valhalla_build_admins", "valhalla_build_tiles"):
        t = time.time()
        sh(["/usr/bin/time", "-v", "-o", os.path.join(D, name + ".time"), os.path.join(binp, name), "-c", cj, pbf], os.path.join(D, name + ".log"))
        for l in open(os.path.join(D, name + ".time")):
            if "Maximum resident" in l: print(name, l.strip(), f"{time.time()-t:.0f}s", flush=True)
    paths = ["valhalla_tiles"]
    for r, ds, fs in os.walk(td):
        for x in ds + fs: paths.append(os.path.relpath(os.path.join(r, x), D))
    lf = os.path.join(D, "list.txt"); open(lf, "w").write("\n".join(sorted(set(paths))) + "\n")
    # 與 build.sh 同：排序後 tar --no-recursion
    subprocess.run(["tar", "cf", tar, "-C", D, "--no-recursion", "-T", lf], check=True)
    print("tar bytes", os.path.getsize(tar))

main()
