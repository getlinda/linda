import os, subprocess, gzip, hashlib, email.utils, shutil
root="/root/apt-serve"
pool=root+"/pool/main/l/linda"
src="/root/aurora-social-test.deb"
nome="aurora-social_2026.12.18.0_amd64.deb"
shutil.copy(src, pool+"/"+nome)
ctl=subprocess.check_output(["dpkg-deb","-f",src]).decode("utf-8","replace")
c={}
for l in ctl.splitlines():
    if ":" in l and not l.startswith(" "): k,v=l.split(":",1); c[k.strip()]=v.strip()
data=open(src,"rb").read()
ds=c.get("Description","").split("\n")
campos=[("Package",c["Package"]),("Version",c["Version"]),("Architecture",c.get("Architecture","amd64")),
 ("Maintainer",c.get("Maintainer","")),("Installed-Size",c.get("Installed-Size","")),
 ("Depends",c.get("Depends","")),("Section",c.get("Section","")),("Priority",c.get("Priority","")),
 ("Homepage",c.get("Homepage","")),("Filename","pool/main/l/linda/"+nome),("Size",str(len(data))),
 ("MD5sum",hashlib.md5(data).hexdigest()),("SHA256",hashlib.sha256(data).hexdigest()),("Description",ds[0])]
bloco="\n".join(f"{k}: {v}" if k.strip() and v else k for k,v in campos)+"\n"
for suite in ("stable","noble","resolute"):
    d=root+"/dists/"+suite+"/main/binary-amd64"
    p=d+"/Packages"
    txt=open(p,"rb").read().decode()
    if "Package: aurora-social" in txt:
        blocos=[b for b in txt.split("\n\n") if not b.startswith("Package: aurora-social")]
        txt="\n\n".join(b for b in blocos if b.strip())+"\n\n"
    open(p,"wb").write((txt+bloco).encode())
    with gzip.open(p+".gz","wb") as g: g.write(open(p,"rb").read())
    hs={"MD5Sum":hashlib.md5,"SHA1":hashlib.sha1,"SHA256":hashlib.sha256,"SHA512":hashlib.sha512}
    L=["Origin: ohackercego","Label: Linda","Suite: "+suite,"Codename: "+suite,
       "Architectures: amd64 arm64" if suite=="stable" else "Architectures: amd64",
       "Components: main","Description: Linda + Aurora Social","Date: "+email.utils.formatdate(usegmt=True)]
    for name,fn in hs.items():
        L.append(name+":")
        arches=["amd64","arm64"] if suite=="stable" else ["amd64"]
        for arch in arches:
            for n in ("Packages","Packages.gz"):
                f=root+"/dists/"+suite+"/main/binary-"+arch+"/"+n
                if not os.path.exists(f): continue
                d2=open(f,"rb").read()
                L.append(" "+fn(d2).hexdigest()+" "+str(len(d2)).rjust(16)+" main/binary-"+arch+"/"+n)
    open(root+"/dists/"+suite+"/Release","wb").write(("\n".join(L)+"\n").encode())
    print(suite,"aurora adicionado")
