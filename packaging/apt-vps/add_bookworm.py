import os, subprocess, gzip, hashlib, email.utils, shutil, glob
root="/root/apt-serve"; pool=root+"/pool/main/l/linda"
src="/root/deb12/packages-debian-12"
itens=[("linda_amd64.deb", glob.glob(src+"/linda_2*.deb")[0]),
       ("linda-python_amd64.deb", glob.glob(src+"/linda-python_*.deb")[0])]
blocos=[]
for nome, origem in itens:
    shutil.copy(origem, pool+"/bookworm_"+nome)
    ctl=subprocess.check_output(["dpkg-deb","-f",origem]).decode()
    c={}
    for l in ctl.splitlines():
        if ":" in l and not l.startswith(" "): k,v=l.split(":",1); c[k.strip()]=v.strip()
    data=open(origem,"rb").read()
    f=[("Package",c["Package"]),("Version",c["Version"]),("Architecture",c["Architecture"]),
       ("Maintainer",c.get("Maintainer","")),("Installed-Size",c.get("Installed-Size","")),
       ("Depends",c.get("Depends","")),("Section",c.get("Section","")),("Priority",c.get("Priority","")),
       ("Homepage",c.get("Homepage","")),("Filename","pool/main/l/linda/bookworm_"+nome),
       ("Size",str(len(data))),("MD5sum",hashlib.md5(data).hexdigest()),
       ("SHA256",hashlib.sha256(data).hexdigest()),("Description",c.get("Description","").split("\n")[0])]
    blocos.append("\n".join(f"{k}: {v}" if v else k for k,v in f))
texto=("\n\n".join(blocos)+"\n").encode()
d=root+"/dists/bookworm/main/binary-amd64"; os.makedirs(d,exist_ok=True)
open(d+"/Packages","wb").write(texto)
with gzip.open(d+"/Packages.gz","wb") as g: g.write(texto)
hs={"MD5Sum":hashlib.md5,"SHA1":hashlib.sha1,"SHA256":hashlib.sha256,"SHA512":hashlib.sha512}
L=["Origin: ohackercego","Label: Linda","Suite: bookworm","Codename: bookworm","Architectures: amd64","Components: main","Description: Linda packages","Date: "+email.utils.formatdate(usegmt=True)]
for name,fn in hs.items():
    L.append(name+":")
    for n in ("Packages","Packages.gz"):
        x=open(d+"/"+n,"rb").read(); L.append(" "+fn(x).hexdigest()+" "+str(len(x)).rjust(16)+" main/binary-amd64/"+n)
open(root+"/dists/bookworm/Release","wb").write(("\n".join(L)+"\n").encode())
print("bookworm criado")
