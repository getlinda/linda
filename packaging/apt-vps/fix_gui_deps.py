import glob, subprocess, os, shutil, gzip, hashlib, email.utils
root="/root/apt-serve"
for suite in ("noble","resolute","stable"):
    p=root+"/dists/"+suite+"/main/binary-amd64/Packages"
    txt=open(p,"rb").read().decode()
    novas=[]
    for bloco in txt.split("\n\n"):
        if bloco.startswith("Package: linda-python"):
            linhas=[]
            for l in bloco.splitlines():
                if l.startswith("Depends:"):
                    extras="libsdl2-2.0-0, libxtst6, libnotify4, libpcre2-32-0, libwebpdemux2"
                    l=l+", "+extras if "libnotify4" not in l else l
                linhas.append(l)
            bloco="\n".join(linhas)
        novas.append(bloco)
    open(p,"wb").write(("\n\n".join(novas)+"\n").encode())
    with gzip.open(p+".gz","wb") as g: g.write(open(p,"rb").read())
    hs={"MD5Sum":hashlib.md5,"SHA1":hashlib.sha1,"SHA256":hashlib.sha256,"SHA512":hashlib.sha512}
    L=["Origin: ohackercego","Label: Linda","Suite: "+suite,"Codename: "+suite,
       "Architectures: amd64 arm64" if suite=="stable" else "Architectures: amd64",
       "Components: main","Description: Linda + Aurora Social","Date: "+email.utils.formatdate(usegmt=True)]
    for name,fn in hs.items():
        L.append(name+":")
        for arch in (["amd64","arm64"] if suite=="stable" else ["amd64"]):
            for n in ("Packages","Packages.gz"):
                f=root+"/dists/"+suite+"/main/binary-"+arch+"/"+n
                d=open(f,"rb").read()
                L.append(" "+fn(d).hexdigest()+" "+str(len(d)).rjust(16)+" main/binary-"+arch+"/"+n)
    open(root+"/dists/"+suite+"/Release","wb").write(("\n".join(L)+"\n").encode())
    print(suite,"gui deps adicionadas")
