function tgn_multiprofile_bank(request_file)
% Generic static TGn A-F channel bank. Full fractional-delay FIRs are retained.
% The Python launcher owns request creation, provenance and NPZ packaging.
% The request pins the exact MATLAB info() geometry observed on this host; any
% WLAN Toolbox change that alters path count, delays or filter length aborts here
% instead of silently producing a different channel model.
r = jsondecode(fileread(request_file));
out = char(r.out_dir);
assert(exist(out,'dir') == 7, 'Output directory must be created by launcher');
assert(r.schema_version == 1, 'Unsupported request schema');
model = char(r.model);
profile = char(r.delay_profile);
assert(~isempty(model) && ~isempty(profile), 'Missing model identity');
assert(~exist(fullfile(out,'matlab_manifest.json'),'file'), 'MATLAB result already complete');
p = r.parameters;
assert(strcmp(p.DelayProfile, profile) && p.SampleRate==20e6 && ...
    p.NumTransmitAntennas==1 && p.NumReceiveAntennas==1 && ...
    p.TransmitReceiveDistance==10 && p.EnvironmentalSpeed==0 && ...
    p.NormalizePathGains && ~p.NormalizeChannelOutputs && ...
    strcmp(p.LargeScaleFadingEffect,'None'), 'Unexpected scientific configuration');
expected = r.expected;
args = {'SampleRate',p.SampleRate,'DelayProfile',p.DelayProfile, ...
    'NumTransmitAntennas',1,'NumReceiveAntennas',1, ...
    'TransmitReceiveDistance',p.TransmitReceiveDistance, ...
    'EnvironmentalSpeed',0,'CarrierFrequency',p.CarrierFrequency, ...
    'NormalizePathGains',true,'NormalizeChannelOutputs',false, ...
    'LargeScaleFadingEffect','None','RandomStream','mt19937ar with seed'};
channel = wlanTGnChannel(args{:},'ChannelFiltering',false,'NumSamples',1, ...
    'OutputDataType','double','Seed',1);
meta = info(channel);
coeff = meta.ChannelFilterCoefficients;
P = numel(meta.PathDelays);
L = size(coeff,2);
expected_shape = [double(expected.filter_shape(1)), double(expected.filter_shape(2))];
assert(isequal(size(coeff), expected_shape), ...
    'Unexpected channel filter shape: expected %s got %s', mat2str(expected_shape), mat2str(size(coeff)));
assert(double(meta.ChannelFilterDelay) == double(expected.filter_delay), ...
    'Unexpected channel filter delay');
assert(P == expected.path_count, 'Unexpected path count: expected %d got %d', expected.path_count, P);
expected_delays = expected.path_delays_seconds(:);
assert(numel(expected_delays)==P && max(abs(meta.PathDelays(:)-expected_delays))<1e-10, ...
    'Unexpected physical delays for this WLAN Toolbox version');
expected_gains = expected.average_path_gains_db(:);
assert(numel(expected_gains)==P && max(abs(meta.AveragePathGains(:)-expected_gains))<1e-6, ...
    'Unexpected average path gains for this WLAN Toolbox version');
shared_file = fullfile(out,'channel_filter.mat');
if exist(shared_file,'file')
    previous=load(shared_file);
    assert(isequal(previous.coeff,coeff) && isequal(previous.meta,meta), 'Filter mismatch');
else
    save(shared_file,'coeff','meta','-v7');
end
chunks = struct('split',{},'offset',{},'count',{},'seed_start',{},'file',{},'sha256',{});
tstart=tic;
for isplit=1:numel(r.splits)
    split=r.splits(isplit);
    for offset=0:r.chunk_size:split.count-1
        n=min(r.chunk_size,split.count-offset);
        name=sprintf('chunk_%s_%09d.mat',split.name,offset);
        file=fullfile(out,name);
        seeds=uint32(split.seed_start+offset+(0:n-1)).';
        if exist(file,'file')
            old=load(file);
            assert(isequal(old.seeds,seeds) && strcmp(old.request_sha256,r.request_identity_sha256), ...
                'Existing chunk identity mismatch');
            assert(isequal(size(old.fir),[n,L]) && isequal(size(old.path_gains),[n,P]), ...
                'Existing chunk dimensions mismatch');
            assert(max(abs(old.fir-old.path_gains*coeff),[],'all')<1e-13, ...
                'Existing chunk FIR does not match saved path gains');
        else
            fir=complex(zeros(n,L));
            path_gains=complex(zeros(n,P));
            for k=1:n
                release(channel);
                channel.Seed=double(seeds(k));
                reset(channel);
                path_gains(k,:)=reshape(channel(),1,[]);
            end
            fir=path_gains*coeff;
            request_sha256=r.request_identity_sha256;
            save([file '.partial'],'fir','path_gains','seeds','request_sha256','-v7');
            movefile([file '.partial'],file);
        end
        chunks(end+1)=struct('split',char(split.name),'offset',offset,'count',n, ...
            'seed_start',split.seed_start+offset,'file',name,'sha256',hash_file(file)); %#ok<AGROW>
        fprintf('BANK %s %s %d/%d elapsed %.1fs\n',model,split.name,offset+n,split.count,toc(tstart));
    end
end
% Direct equivalence at each split's first, middle and last independent seed.
validation_seeds=[];
for isplit=1:numel(r.splits)
    s=r.splits(isplit);
    validation_seeds=[validation_seeds, s.seed_start + unique([0,floor((s.count-1)/2),s.count-1])]; %#ok<AGROW>
end
validation_seeds=uint32(validation_seeds(:));
rng(2147483,'twister');
validation_input=complex(randn(2048,1),randn(2048,1));
validation_output=complex(zeros(2048,numel(validation_seeds)));
validation_fir=complex(zeros(numel(validation_seeds),L));
validation_gains=complex(zeros(numel(validation_seeds),P));
checks=struct('seed',{},'maximum_absolute_error',{},'relative_l2_error',{}, ...
    'path_gain_maximum_variation',{},'gain_only_difference',{},'passed',{});
for k=1:numel(validation_seeds)
    seed=double(validation_seeds(k));
    full=wlanTGnChannel(args{:},'Seed',seed,'PathGainsOutputPort',true);
    [y,g]=full(validation_input);
    release(channel); channel.Seed=seed; reset(channel);
    gp=reshape(channel(),1,[]);
    h=gp*coeff;
    reconstructed=filter(h,1,validation_input);
    absolute=max(abs(y-reconstructed));
    relative=norm(y-reconstructed)/norm(y);
    variation=max(abs(g-reshape(g(1,:),1,[])),[],'all');
    gain_difference=max(abs(gp-reshape(g(1,:),1,[])));
    passed=absolute<1e-11 && relative<1e-12 && variation==0 && gain_difference==0;
    assert(passed,'Official %s full-filter equivalence failed for seed %d',model,seed);
    checks(end+1)=struct('seed',seed,'maximum_absolute_error',absolute, ...
        'relative_l2_error',relative,'path_gain_maximum_variation',variation, ...
        'gain_only_difference',gain_difference,'passed',passed); %#ok<AGROW>
    validation_output(:,k)=y; validation_fir(k,:)=h; validation_gains(k,:)=gp;
    release(full);
end
validation_file=fullfile(out,'validation.mat');
if exist(validation_file,'file')
    prior=load(validation_file);
    assert(isequal(prior.validation_seeds,validation_seeds) && ...
        isequal(prior.validation_input,validation_input) && ...
        isequal(prior.validation_output,validation_output) && ...
        isequal(prior.validation_fir,validation_fir) && ...
        isequal(prior.validation_gains,validation_gains), 'Interrupted validation evidence differs');
else
    save(validation_file,'validation_seeds','validation_input','validation_output', ...
        'validation_fir','validation_gains','-v7');
end
m=struct('schema_version',1,'status','completed','model',model, ...
    'delay_profile',profile, ...
    'implementation','MATLAB WLAN Toolbox wlanTGnChannel', ...
    'request_identity_sha256',r.request_identity_sha256, ...
    'matlab_version',version,'wlan_version',ver('wlan'),'parameters',p, ...
    'path_delays_seconds',meta.PathDelays,'average_path_gains_db',meta.AveragePathGains, ...
    'path_count',P, ...
    'channel_filter_delay_samples',meta.ChannelFilterDelay, ...
    'channel_filter_coefficient_shape',size(coeff), ...
    'fir_length',L,'normalization','Official ensemble path-gain normalization only; no per-realization normalization', ...
    'chunks',chunks,'validation',struct('passed',true,'checks',checks), ...
    'elapsed_seconds',toc(tstart),'shared_filter_file','channel_filter.mat', ...
    'shared_filter_sha256',hash_file(shared_file), ...
    'validation_file','validation.mat','validation_sha256',hash_file(validation_file));
write_json(fullfile(out,'matlab_manifest.json'),m);
fprintf('TGN_BANK_COMPLETED %s %.3fs\n',model,toc(tstart));
end

function write_json(file,value)
assert(~exist(file,'file'),'Refusing overwrite');
fid=fopen(file,'w'); assert(fid>=0,'Cannot create output');
cleanup=onCleanup(@() fclose(fid)); %#ok<NASGU>
fprintf(fid,'%s\n',jsonencode(value,'PrettyPrint',true));
end

function digest=hash_file(file)
fid=fopen(file,'rb'); assert(fid>=0,'Cannot read hash input');
cleanup=onCleanup(@() fclose(fid)); %#ok<NASGU>
md=java.security.MessageDigest.getInstance('SHA-256');
while ~feof(fid)
    bytes=fread(fid,1024*1024,'*uint8');
    md.update(typecast(bytes,'int8'));
end
digest=lower(reshape(dec2hex(typecast(md.digest(),'uint8'),2).',1,[]));
end
