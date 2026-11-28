function tgnb_channel_bank(request_file)
% Official static TGn-B channel bank. Full fractional-delay FIRs are retained.
% The Python launcher owns request creation, provenance and NPZ packaging.
r = jsondecode(fileread(request_file));
out = char(r.out_dir);
assert(exist(out,'dir') == 7, 'Output directory must be created by launcher');
assert(strcmp(r.model,'TGn-B') && r.schema_version == 1, 'Unsupported request');
assert(~exist(fullfile(out,'matlab_manifest.json'),'file'), 'MATLAB result already complete');
p = r.parameters;
assert(strcmp(p.DelayProfile,'Model-B') && p.SampleRate==20e6 && ...
    p.NumTransmitAntennas==1 && p.NumReceiveAntennas==1 && ...
    p.TransmitReceiveDistance==10 && p.EnvironmentalSpeed==0 && ...
    p.NormalizePathGains && ~p.NormalizeChannelOutputs && ...
    strcmp(p.LargeScaleFadingEffect,'None'), 'Unexpected scientific configuration');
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
assert(isequal(size(coeff),[9,17]) && meta.ChannelFilterDelay==7, ...
    'Unexpected TGn-B filter shape/delay: inspect library version before proceeding');
assert(max(abs(meta.PathDelays - (0:8)*1e-8)) < 1e-20, 'Unexpected physical delays');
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
            assert(isequal(size(old.fir),[n,17]) && isequal(size(old.path_gains),[n,9]), ...
                'Existing chunk dimensions mismatch');
            assert(max(abs(old.fir-old.path_gains*coeff),[],'all')<1e-13, ...
                'Existing chunk FIR does not match saved path gains');
        else
            fir=complex(zeros(n,17));
            path_gains=complex(zeros(n,9));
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
        fprintf('BANK %s %d/%d elapsed %.1fs\n',split.name,offset+n,split.count,toc(tstart));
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
validation_fir=complex(zeros(numel(validation_seeds),17));
validation_gains=complex(zeros(numel(validation_seeds),9));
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
    assert(passed,'Official TGn full-filter equivalence failed for seed %d',seed);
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
m=struct('schema_version',1,'status','completed','model','TGn-B', ...
    'implementation','MATLAB WLAN Toolbox wlanTGnChannel', ...
    'request_identity_sha256',r.request_identity_sha256, ...
    'matlab_version',version,'wlan_version',ver('wlan'),'parameters',p, ...
    'path_delays_seconds',meta.PathDelays,'average_path_gains_db',meta.AveragePathGains, ...
    'channel_filter_delay_samples',meta.ChannelFilterDelay, ...
    'channel_filter_coefficient_shape',size(coeff), ...
    'fir_length',size(coeff,2),'normalization','Official ensemble path-gain normalization only; no per-realization normalization', ...
    'chunks',chunks,'validation',struct('passed',true,'checks',checks), ...
    'elapsed_seconds',toc(tstart),'shared_filter_file','channel_filter.mat', ...
    'shared_filter_sha256',hash_file(shared_file), ...
    'validation_file','validation.mat','validation_sha256',hash_file(validation_file));
write_json(fullfile(out,'matlab_manifest.json'),m);
fprintf('TGN_BANK_COMPLETED %.3fs\n',toc(tstart));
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
