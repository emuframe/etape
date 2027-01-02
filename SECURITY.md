# Security

Espanol mas abajo.

## Reporting a vulnerability

Please report security problems privately, through GitHub's private
vulnerability reporting: the **Security** tab of this repository, then
**Report a vulnerability**.  Do not open a public issue for them.

Say what you found, the version (the `VERSION` file, `ETAP001I` on z/OS),
how to reproduce it and its effect.  Reporting privately lets the problem
be fixed before anyone can exploit it.  This is a laboratory project
without support (`LICENSE`): every report is read, and when a problem is
fixed, the fix goes into a later beta release with a note in its release
notes; there is no commitment to answer or to fix.

In scope: the z/OS part (the load modules), the tape server, its API and
web, the operator tools, the container image and the release process.
Known limits that are not vulnerabilities in themselves are listed in
`ETAPE_BETA_LIMITS.en.md` (for example: the connection between z/OS and the
tape server goes in the clear while TLS is not turned on).

## Supply chain

ETAPE runs authorized on z/OS, in the I/O path of the system.  What you
install must be exactly what was published.

**Verify every download** before using it:

```
sha256sum -c SHA256SUMS --ignore-missing
gh attestation verify etape-zos-0.1.10.xmit --repo emuframe/etape
```

- `SHA256SUMS` proves the file is complete and unchanged.
- The attestation (Sigstore, recorded in a public transparency log) proves
  the file was published by this repository's release workflow, from the
  tagged commit.  There is no long-lived signing key to steal.
- The z/OS load modules are built on z/OS from private sources and
  published unchanged; the attestation covers their publication, not
  their build.

**Dependencies.**

- The tape server uses only the Python standard library: no packages
  from PyPI.
- The administration web is published already built (`web/dist`); its
  sources are not in this repository.  Before each release the
  maintainer builds it from its lockfile (`npm ci`, exact versions with
  their hashes) and audits its dependencies (`npm audit`).  The release
  workflow neither builds nor audits it: as for the z/OS modules, the
  attestation covers its publication, not its build.  The CycloneDX SBOM
  (`web/sbom.cdx.json`, also a release file with its own attestation)
  describes what was built.
- The container image starts from a base image pinned by its digest.
- The z/OS part contains no third-party code.

**Release process.**  A release is created only by the workflow
`.github/workflows/release.yml`, only for a version tag; its actions are
pinned by commit.

## Seguridad (espanol)

Los problemas de seguridad se comunican en privado por GitHub: la pestana
**Security** del repositorio y **Report a vulnerability**; nunca en
publico.  Indicar lo encontrado, la version, como reproducirlo y su
efecto.  Avisar en privado permite corregirlo antes de que nadie lo
aproveche.  Es un proyecto de laboratorio sin soporte (`LICENSE`): cada
aviso se lee y, cuando se corrige un problema, la correccion va en una
beta posterior con una nota en sus notas de la version; no hay compromiso
de contestar ni de corregir.

**Verificar cada descarga** antes de usarla, con `SHA256SUMS` y
`gh attestation verify` (arriba).  La atestacion demuestra que el fichero
lo publico el workflow de release de este repositorio desde el commit de
la etiqueta; los modulos de z/OS se construyen en z/OS desde fuentes
privadas y se publican sin cambios.  El servidor solo usa la biblioteca estandar de Python.
La web se publica ya construida y sus fuentes no estan en este
repositorio: antes de cada release el mantenedor la construye desde su
lockfile (`npm ci`) y audita sus dependencias (`npm audit`); el workflow
de release no la construye ni la audita (la atestacion cubre su
publicacion, no su construccion), y su SBOM describe lo construido.  La
imagen de contenedor parte de una base fijada por su digest.
