// Built for the selected Simulator SDK on demand. No app is installed.
#import <Foundation/Foundation.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 3) return 2;
        NSString *url = @(argv[1]);
        NSInteger port = [@(argv[2]) integerValue];
        NSURLSessionConfiguration *config = [NSURLSessionConfiguration ephemeralSessionConfiguration];
        if (port > 0) {
            config.connectionProxyDictionary = @{
                @"HTTPEnable": @YES, @"HTTPProxy": @"127.0.0.1", @"HTTPPort": @(port),
                @"HTTPSEnable": @YES, @"HTTPSProxy": @"127.0.0.1", @"HTTPSPort": @(port)
            };
        }
        config.timeoutIntervalForResource = 10;
        NSURLSession *session = [NSURLSession sessionWithConfiguration:config];
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        __block int result = 1;
        [[session dataTaskWithURL:[NSURL URLWithString:url]
                completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
            NSString *value = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
            if ([value isEqualToString:url.lastPathComponent]) {
                puts("PacketEmu OK");
                result = 0;
            } else {
                fprintf(stderr, "NSURLSession %ld\n", (long)error.code);
            }
            dispatch_semaphore_signal(done);
        }] resume];
        dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 13 * NSEC_PER_SEC));
        return result;
    }
}
