#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <net/route.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <unistd.h>
static void ethernet(void) {
  int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
  struct ifreq dev = {.ifr_name = "eth0"};
  for (int retry = 0; retry < 30 && ioctl(fd, SIOCGIFFLAGS, &dev) < 0; ++retry)
    usleep(50000);
  dev.ifr_flags |= IFF_UP;
  if (ioctl(fd, SIOCSIFFLAGS, &dev) < 0)
    perror("link");
  struct sockaddr_in *ip = (struct sockaddr_in *)&dev.ifr_addr;
  ip->sin_family = AF_INET;
  ip->sin_addr.s_addr = inet_addr("10.0.2.15");
  if (ioctl(fd, SIOCSIFADDR, &dev) < 0)
    perror("ip");
  ip->sin_addr.s_addr = inet_addr("255.255.255.0");
  if (ioctl(fd, SIOCSIFNETMASK, &dev) < 0)
    perror("mask");
  struct rtentry rt = {0};
  rt.rt_dst.sa_family = rt.rt_genmask.sa_family = AF_INET;
  struct sockaddr_in *gw = (struct sockaddr_in *)&rt.rt_gateway;
  gw->sin_family = AF_INET;
  gw->sin_addr.s_addr = inet_addr("10.0.2.2");
  rt.rt_flags = RTF_UP | RTF_GATEWAY;
  if (ioctl(fd, SIOCADDRT, &rt) < 0)
    perror("route");
  close(fd);
}
static void fail(const char *s) {
  perror(s);
  sleep(2);
  _exit(1);
}
static void module(char *file) {
  int fd = open(file, O_RDONLY | O_CLOEXEC);
  if (fd < 0)
    return;
  if (syscall(SYS_finit_module, fd, "", 0) && errno != EEXIST)
    perror(file);
  close(fd);
}
static void disk(const char *name, const char *dir, int ro) {
  char buf[128];
  sprintf(buf, "/sys/block/%s/dev", name);
  FILE *f = 0;
  for (int i = 0; i < 120 && !f; i++) {
    f = fopen(buf, "r");
    if (!f)
      usleep(50000);
  }
  if (!f)
    fail(buf);
  int major, minor;
  if (fscanf(f, "%d:%d", &major, &minor) != 2)
    fail("dev number");
  fclose(f);
  if (mknod(name, S_IFBLK | 0600, makedev(major, minor)))
    fail(name);
  if (mount(name, dir, "ext4", ro ? MS_RDONLY : MS_NOATIME, ""))
    fail(dir);
}
int main(int argc, char **argv) {
  umask(0);
  mkdir("/proc", 0755);
  mkdir("/sys", 0755);
  mkdir("/root", 0755);
  if (mount("proc", "/proc", "proc", 0, NULL))
    fail("proc");
  if (mount("sys", "/sys", "sysfs", 0, NULL))
    fail("sys");
  puts("PacketEmu ARM64");
  FILE *f = fopen("/load", "r");
  char b[256];
  if (!f)
    fail("/load");
  while (fgets(b, sizeof b, f)) {
    b[strcspn(b, "\n")] = 0;
    module(b);
  }
  fclose(f);
  ethernet();
  disk("vda", "/root", 1);
  disk("vdb", "/root/data", 0);
  disk("vdc", "/root/dev", 0);
  if (mount("selinuxfs", "/sys/fs/selinux", "selinuxfs", 0, NULL))
    fail("policy mount");
  int file = open("/root/vendor/etc/selinux/precompiled_sepolicy", O_RDONLY);
  if (file < 0)
    fail("read policy");
  struct stat stat;
  if (fstat(file, &stat) || stat.st_size < 1000 || stat.st_size > 4194304)
    fail("policy length");
  void *data = malloc(stat.st_size);
  if (read(file, data, stat.st_size) != stat.st_size)
    fail("policy read");
  close(file);
  file = open("/sys/fs/selinux/load", O_WRONLY);
  if (file < 0 || write(file, data, stat.st_size) != stat.st_size)
    fail("policy load");
  close(file);
  free(data);
  if (chdir("/root/dev"))
    fail("devdir");
  mknod("null", S_IFCHR | 0666, makedev(1, 3));
  mknod("zero", S_IFCHR | 0666, makedev(1, 5));
  mknod("full", S_IFCHR | 0666, makedev(1, 7));
  mknod("random", S_IFCHR | 0666, makedev(1, 8));
  mknod("urandom", S_IFCHR | 0666, makedev(1, 9));
  mknod("kmsg", S_IFCHR | 0600, makedev(1, 11));
  mknod("tty", S_IFCHR | 0666, makedev(5, 0));
  mknod("console", S_IFCHR | 0600, makedev(5, 1));
  // The private /dev is an empty ext4 volume, not devtmpfs. vold opens this
  // node as root before handing the emulated storage mount to MediaProvider.
  if (mknod("fuse", S_IFCHR | 0600, makedev(10, 229)) && errno != EEXIST)
    fail("fuse");
  umount2("/proc", MNT_DETACH);
  umount2("/sys", MNT_DETACH);
  if (chdir("/root") || mount(".", "/", 0, MS_MOVE, NULL) || chroot(".") ||
      chdir("/"))
    fail("root");
  argv[0] = "/init";
  execv(argv[0], argv);
  fail("exec");
  return 1;
}
