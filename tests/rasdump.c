/* Independent check: decode PWG or Apple raster with CUPS's own library to PPM/PGM files */
#include <cups/raster.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
int main(int c,char**v){int fd=open(v[1],O_RDONLY);cups_raster_t*r=cupsRasterOpen(fd,CUPS_RASTER_READ);cups_page_header2_t h;int n=0;
 while(cupsRasterReadHeader2(r,&h)){n++;char fn[512];snprintf(fn,512,"%s-%d.pnm",v[2],n);FILE*o=fopen(fn,"wb");unsigned char*b=malloc(h.cupsBytesPerLine);
  fprintf(o,"P%d\n%u %u\n",h.cupsBitsPerPixel==1?4:h.cupsNumColors==3?6:5,h.cupsWidth,h.cupsHeight);if(h.cupsBitsPerPixel>1)fprintf(o,"255\n");
  for(unsigned y=0;y<h.cupsHeight;y++){if(cupsRasterReadPixels(r,b,h.cupsBytesPerLine)<h.cupsBytesPerLine){printf("SHORT READ page %d line %u\n",n,y);return 2;}
   if(h.cupsBitsPerPixel==8&&h.cupsColorSpace==CUPS_CSPACE_K)for(unsigned i=0;i<h.cupsBytesPerLine;i++)b[i]=255-b[i];fwrite(b,1,h.cupsBytesPerLine,o);}
  fclose(o);free(b);printf("page %d %ux%u %ubpp cs=%u res=%ux%u dup=%d tum=%d total=%u size=%s\n",n,h.cupsWidth,h.cupsHeight,h.cupsBitsPerPixel,h.cupsColorSpace,h.HWResolution[0],h.HWResolution[1],h.Duplex,h.Tumble,h.cupsInteger[0],h.cupsPageSizeName);}
 return n?0:1;}
