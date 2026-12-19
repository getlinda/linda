import os, subprocess, gzip, hashlib, email.utils, shutil, glob
root="/root/apt-serve"
shutil.rmtree(root, ignore_errors=True)
pool=root+"/pool/main/l/linda"
os.makedirs(pool, exist_ok=True)
src="/root/final-debs"
mapa={
 "stable":[("linda_amd64.deb", glob.glob(src+"/packages-debian/linda_2*.deb")[0]),
           ("linda-python_amd64.deb", glob.glob(src+"/packages-debian/linda-python_*.deb")[0]),
           ("linda_arm64.deb", glob.glob(src+"/packages-debian-arm64/linda_2*.deb")[0]),
           ("linda-python_arm64.deb", glob.glob(src+"/packages-debian-arm64/linda-python_*.deb")[0])],
 "noble":[("linda_amd64.deb", glob.glob(src+"/packages-ubuntu-24.04/linda_2*.deb")[0]),
          ("linda-python_amd64.deb", glob.glob(src+"/packages-ubuntu-24.04/linda-python_*.deb")[0])],
 "resolute":[("linda_amd64.deb", glob.glob(src+"/packages-ubuntu/linda_2*.deb")[0]),
             ("linda-python_amd64.deb", glob.glob(src+"/packages-ubuntu/linda-python_*.deb")[0])],
}
for suite, itens in mapa.items():
    blocos=[]
    arches=set()
    for nome, origem in itens:
        shutil.copy(origem, pool+"/"+suite+"_"+nome)
        ctl=subprocess.check_output(["dpkg-deb","-f",origem]).decode("utf-8","replace")
        c={}
        for l in ctl.splitlines():
            if ":" in l and not l.startswith(" "): k,v=l.split(":",1); c[k.strip()]=v.strip()
        arch=c.get("Architecture","amd64"); arches.add(arch)
        data=open(origem,"rb").read()
        ds=c.get("Description","").split("\n")
        f=[("Package",c.get("Package","")),("Version",c.get("Version","")),("Architecture",arch),
           ("Maintainer",c.get("Maintainer","")),("Installed-Size",c.get("Installed-Size","")),
           ("Depends",c.get("Depends","")+(", python3-xkbcommon" if c.get("Package")=="linda-python" and "python3 (>= 3.13)" in c.get("Depends","") and "python3-xkbcommon" not in c.get("Depends","") else "")),
           ("Section",c.get("Section","")),("Priority",c.get("Priority","")),
           ("Homepage",c.get("Homepage","")),("Filename","pool/main/l/linda/"+suite+"_"+nome),
           ("Size",str(len(data))),("MD5sum",hashlib.md5(data).hexdigest()),
           ("SHA256",hashlib.sha256(data).hexdigest()),("Description",ds[0])]+[("  "+x,"") for x in ds[1:] if x]
        blocos.append("\n".join(f"{k}: {v}" if k.strip() and v else k for k,v in f))
    texto=("\n\n".join(blocos)+"\n").encode()
    for arch in arches:
        d=root+"/dists/"+suite+"/main/binary-"+arch
        os.makedirs(d, exist_ok=True)
        # só os blocos da arquitetura
        sel="\n\n".join(b for b in texto.decode().split("\n\n") if "Architecture: "+arch+"\n" in b+"\n")+"\n"
        sel=sel.encode()
        open(d+"/Packages","wb").write(sel)
        with gzip.open(d+"/Packages.gz","wb") as g: g.write(sel)
    hs={"MD5Sum":hashlib.md5,"SHA1":hashlib.sha1,"SHA256":hashlib.sha256,"SHA512":hashlib.sha512}
    L=["Origin: ohackercego","Label: Linda","Suite: "+suite,"Codename: "+suite,
       "Architectures: "+" ".join(sorted(arches)),"Components: main","Description: Linda packages","Date: "+email.utils.formatdate(usegmt=True)]
    for name,fn in hs.items():
        L.append(name+":")
        for arch in sorted(arches):
            for n in ("Packages","Packages.gz"):
                data=open(root+"/dists/"+suite+"/main/binary-"+arch+"/"+n,"rb").read()
                L.append(" "+fn(data).hexdigest()+" "+str(len(data)).rjust(16)+" main/binary-"+arch+"/"+n)
    open(root+"/dists/"+suite+"/Release","wb").write(("\n".join(L)+"\n").encode())
    print(suite, sorted(arches))
